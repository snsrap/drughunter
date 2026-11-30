/* Activity cliffs: the ranked pairs of the open dataset and, for the selected pair, the two
   structures side by side with the atoms that differ highlighted.

   The panel needs the dataset and nothing else. It asks the server for the list when a
   dataset opens (`follow`, registered ahead of the views) and again when the form is applied:
   the server answers "preparing" or "searching" while the similarity service works and the page
   asks again until it is made. Selecting a pair starts its comparison -- a job of its own, on
   demand for that pair only, which can be cancelled -- and reads the models' readings of it.
   What is said, and how, is model/cliffs.js's and testable. Everything the server sends goes
   through esc(); the drawings go through safeSvg(). */

import {state, commit} from "../core/state.js";
import {$, esc, attr, setHTML} from "../core/dom.js";
import * as api from "../core/api.js";
import * as C from "../model/cliffs.js";
import {makeLatest} from "../model/dataset.js";
import {safeSvg} from "../model/svg.js";

const latestList = makeLatest(), latestCompare = makeLatest(), latestModels = makeLatest();
let task = C.idleTask();
let compare = C.idleCompare();
let models = {pair: null, phase: "idle", data: null, error: "", choice: ""};
let open = true;
let formError = "";
let timer = null, compareTimer = null;

const info = err => ({message: err && err.message, status: err && err.status, stale: err instanceof api.StaleServerError});

/* ---------------- the list ---------------- */

/* On every commit, ahead of the views: a dataset that is ready and is not the one the task is for
   starts a request with the server's defaults. Nothing here commits. */
export function follow(st){
  const id = st.dataset.ready ? st.dataset.ready.dataset_id : null;
  if (id === task.dataset) return;
  stop();
  resetPair();
  if (!id){ task = C.idleTask(); return; }
  const ask = C.requestBody(id, {}).body;
  task = C.startTask(id, ask);
  go(ask);
}

function stop(){
  latestList.issue(); latestCompare.issue(); latestModels.issue();
  clearTimeout(timer); clearTimeout(compareTimer);
  timer = compareTimer = null;
}

function resetPair(){
  compare = C.idleCompare();
  models = {pair: null, phase: "idle", data: null, error: "", choice: ""};
}

async function go(ask){
  const ticket = latestList.issue(), id = task.dataset;
  let ans = null, error = null;
  try{ ans = await api.cliffs(ask); }catch(err){ error = info(err); }
  if (!latestList.current(ticket)) return;
  task = error ? C.failed(task, id, ask, error) : C.answered(task, id, ask, ans);
  const next = C.nextAction(task);
  if (next) timer = setTimeout(() => { if (task.ask === ask && task.dataset === id) go(ask); }, next.delay);
  commit();
}

function apply(){
  const ds = state.dataset.ready;
  if (!ds) return;
  const made = C.requestBody(ds.dataset_id, {minSimilarity: $("cl-sim").value, minDelta: $("cl-delta").value,
    limit: $("cl-limit").value});
  formError = made.error || "";
  if (made.error){ commit(); return; }
  stop();
  resetPair();
  task = C.startTask(ds.dataset_id, made.body);
  go(made.body);
  commit();
}

/* ---------------- one pair ---------------- */

function select(key){
  const entry = pairs().find(r => r.key === key);
  if (!entry || task.selected === key) return;
  stop2();
  task = Object.assign({}, task, {selected: key});
  const a = Math.min(...entry.rows), b = Math.max(...entry.rows);
  compare = C.startCompare(key);
  models = {pair: key, phase: C.isLabels(task.result) ? "idle" : "loading", data: null, error: "", choice: ""};
  runCompare(key, a, b);
  if (models.phase === "loading") runModels(key, a, b);
  commit();
}

function stop2(){
  latestCompare.issue(); latestModels.issue();
  clearTimeout(compareTimer); compareTimer = null;
}

async function runCompare(key, a, b){
  const ticket = latestCompare.issue(), id = task.dataset;
  let p = null, error = null;
  try{ p = await api.startCliffCompare({dataset_id: id, row_a: a, row_b: b}); }catch(err){ error = info(err); }
  if (!latestCompare.current(ticket)) return;
  if (error) compare = C.compareFailed(compare, key, error);
  else{ compare = C.compareProgressed(compare, key, p); }
  commit();
  poll(key, ticket);
}

function poll(key, ticket){
  const delay = C.compareDelay(compare);
  if (delay === null || !compare.job || !compare.job.id) return;
  compareTimer = setTimeout(async () => {
    if (!latestCompare.current(ticket)) return;
    let p = null, error = null;
    try{ p = await api.cliffCompareProgress(compare.job.id); }catch(err){ error = info(err); }
    if (!latestCompare.current(ticket)) return;
    compare = error ? C.compareFailed(compare, key, error) : C.compareProgressed(compare, key, p);
    commit();
    poll(key, ticket);
  }, delay);
}

async function cancelCompare(){
  if (!C.canCancel(compare)) return;
  const key = compare.pair, id = compare.job.id;
  try{ const p = await api.cancelCliffCompare(id); compare = C.compareProgressed(compare, key, p); }
  catch(err){ compare = C.compareFailed(compare, key, info(err)); }
  latestCompare.issue();
  clearTimeout(compareTimer);
  commit();
}

async function runModels(key, a, b){
  const ticket = latestModels.issue(), id = task.dataset;
  let data = null, error = "";
  try{ data = await api.cliffModels(id, a, b); }catch(err){ error = (err && err.message) || "could not read the models"; }
  if (!latestModels.current(ticket) || models.pair !== key) return;
  models = Object.assign({}, models, {phase: error ? "error" : "ready", data, error});
  commit();
}

/* The listed pairs, in order: cliffs, then the similarity-1 pairs. */
function pairs(){
  if (task.phase !== "ready" || C.isRefusal(task.result)) return [];
  return C.cliffRows(task.result).concat(C.indistinguishableRows(task.result));
}

/* ---------------- view ---------------- */

export function render(st){
  const ds = st.dataset.ready;
  $("cl-panel").hidden = !ds;
  if (!ds) return;
  $("cl-panel").classList.toggle("closed", !open);
  const ready = task.phase === "ready" && !C.isRefusal(task.result);
  $("cl-n").textContent = ready ? (C.isLabels(task.result) ? "label flips" : "fingerprint cliffs") : "";
  $("cl-result").setAttribute("aria-busy", task.phase === "waiting");
  const m = $("cl-msg"), bad = task.phase === "error" ? task.error : formError;
  m.className = "pdbq-msg" + (bad ? " err" : "");
  setHTML(m, esc(task.phase === "waiting" ? C.waitingText(task.state) : bad));
  $("cl-go").disabled = task.phase === "waiting";
  setHTML($("cl-result"), task.phase === "ready" ? answer(task.result) : "");
  $("cl-result").querySelectorAll("[data-pair]").forEach(b =>
    b.setAttribute("aria-pressed", String(b.dataset.pair === task.selected)));
  const cmp = $("cl-compare");
  cmp.hidden = !(task.selected && task.phase === "ready");
  setHTML(cmp, cmp.hidden ? "" : comparison());
}

const note = (n) => "<p class='snote clnote " + n.kind + "'>" + esc(n.text) + "</p>";

function answer(r){
  if (C.isRefusal(r))
    return "<div class='sempty'><b>" + esc(C.REFUSALS[r.status]) + "</b><span>" + esc(r.reason) + "</span></div>";
  const labels = C.isLabels(r);
  let html = "<p class='snote'>" + esc(C.DEFINITION_NOTE) + "</p>";
  html += "<p class='clhead'><b>" + esc(C.headline(r)) + "</b> " + esc(C.thresholdText(r)) + "</p>";
  html += C.candidateNotes(r).map(note).join("");
  const ex = C.exclusionRows(r);
  html += "<p class='snote'>" + esc(String(r.counts.excluded_total)) + " pairs were left out as not comparable" +
    (ex.length ? ":" : ".") + "</p>";
  if (ex.length)
    html += "<table class='stab'>" + ex.map(x => "<tr><th scope='row'>" + esc(x.label) + "</th><td class='mono'>" +
      esc(x.value) + "</td><td>" + esc(x.note) + "</td></tr>").join("") + "</table>";
  html += "<h4>" + (labels ? "Label flips between near neighbours" : "Ranked pairs") + "</h4>";
  const rows = C.cliffRows(r);
  html += rows.length ? table(rows, labels) : "<p class='snote'>No pair qualifies at these thresholds.</p>";
  const ind = C.indistinguishableRows(r);
  if (ind.length){
    html += "<h4>Indistinguishable by ECFP4, different structures</h4><p class='snote'>" + esc(C.INDISTINGUISHABLE_NOTE) + "</p>" +
      table(ind, labels, true);
  }
  const rep = C.replicatedRows(r);
  html += "<h4>Same canonical structure</h4><p class='snote'>" + esc(C.SAME_STRUCTURE_NOTE) + "</p>" +
    (rep.length ? "<table class='stab'>" + rep.map(x => "<tr><th scope='row'>rows " + esc(x.rows) + "</th><td>" +
      esc(x.assays) + "</td></tr>").join("") + "</table>" : "<p class='snote'>None.</p>");
  return html;
}

function table(rows, labels, noScore){
  const head = labels
    ? ["", "Similarity", "Label (row)", "Label (row)", "Assay"]
    : [noScore ? "" : "#", "Similarity", "Higher (row)", "Lower (row)", "Difference", noScore ? "" : "SALI", "Assay"];
  return "<div class='cltab'><table class='stab clrows'><thead><tr>" + head.map(h => "<th scope='col'>" + esc(h) + "</th>").join("") +
    "</tr></thead><tbody>" + rows.map(x => "<tr><td>" + "<button class='btn clpick' type='button' data-pair='" + attr(x.key) +
    "' aria-pressed='false' aria-label='" + attr("Compare rows " + x.rows.join(" and ")) + "'>" + esc(x.rank || "▸") + "</button></td>" +
    "<td class='mono'>" + esc(x.similarity || "1.000") + "</td>" +
    "<td class='mono'>" + esc(x.first) + " <span class='clrow'>(" + esc(x.rows[0]) + ")</span></td>" +
    "<td class='mono'>" + esc(x.second) + " <span class='clrow'>(" + esc(x.rows[1]) + ")</span></td>" +
    (labels ? "" : "<td class='mono'>" + esc(x.delta) + "</td><td class='mono'>" + esc(noScore ? "no SALI" : x.score) + "</td>") +
    "<td>" + esc(x.assay) + "</td></tr>").join("") + "</tbody></table></div>";
}

function comparison(){
  const entry = pairs().find(r => r.key === task.selected);
  if (!entry) return "";
  const v = C.comparisonView(compare), res = compare.result;
  let html = "<h4>Rows " + esc(entry.rows[0]) + " and " + esc(entry.rows[1]) + "</h4>";
  if (v){
    html += "<div class='clstat' role='status'><span>" + esc(v.text) + "</span>" +
      (v.label ? " <b class='cllabel'>" + esc(v.label) + "</b>" : "") +
      (C.canCancel(compare) ? " <button class='btn' type='button' id='cl-cancel'>Cancel</button>" : "") + "</div>";
  }
  const svgs = res && (res.svg_a || res.svg_b);
  if (svgs){
    const first = Math.min(...entry.rows);
    const cap = id => "row " + id + (entry.pair.high && entry.pair.high.row_id === id ? " · " + C.fixed(entry.pair.high.value, 2)
      : entry.pair.low && entry.pair.low.row_id === id ? " · " + C.fixed(entry.pair.low.value, 2)
      : entry.pair.a && entry.pair.a.row_id === id ? " · " + entry.pair.a.label : entry.pair.b ? " · " + entry.pair.b.label : "");
    const second = Math.max(...entry.rows);
    html += "<div class='clfigs'><figure><div class='clsvg'>" + safeSvg(res.svg_a) + "</div><figcaption>" + esc(cap(first)) +
      "</figcaption></figure><figure><div class='clsvg'>" + safeSvg(res.svg_b) + "</div><figcaption>" + esc(cap(second)) +
      "</figcaption></figure></div>";
    if (res.settings) html += "<p class='snote'>" + esc(C.settingsText(res)) + "</p>";
  }
  return html + modelBlock();
}

function modelBlock(){
  if (models.phase === "idle" || models.phase === "loading")
    return models.phase === "loading" ? "<p class='snote'>Reading the models' predictions for this pair…</p>" : "";
  if (models.phase === "error") return "<p class='snote'>Could not read the models: " + esc(models.error) + "</p>";
  const d = models.data;
  if (!d.available) return "<p class='snote'>No model overlay: " + esc(d.reason) + ".</p>";
  if (!d.models.length) return "<p class='snote'>No model has been applied to this dataset: predict it with a registered model to see its reading here.</p>";
  const choice = d.models.find(m => m.key === models.choice);
  let html = "<label class='fld clmodel'><span class='eyebrow'>Model overlay</span><select id='cl-model'>" +
    "<option value=''>None</option>" + d.models.map(m => "<option value='" + attr(m.key) + "'" + (m.key === models.choice ? " selected" : "") + ">" +
    esc(m.experiment.name) + "</option>").join("") + "</select></label>";
  if (choice){
    const v = C.modelView(choice, task.result.units);
    html += "<div class='clmv'><b>" + esc(v.name) + "</b> · " + esc(v.label) + "<ul>" +
      v.sides.map(s => "<li>" + (s.side === "high" ? "higher-activity" : "lower-activity") + " structure (row " + esc(s.row) + "): " + esc(s.text) + "</li>").join("") + "</ul>" +
      (v.delta ? "<p>" + esc(v.delta) + "</p>" : "") +
      "<p class='clflag" + (v.flag.ok ? " ok" : "") + "'>" + esc(v.flag.text) + "</p>" +
      (v.flag.note ? "<p class='snote'>" + esc(v.flag.note) + "</p>" : "") +
      "<p class='snote'>" + esc(v.training.text) + "</p>" +
      (v.training.lines.length ? "<ul class='snote'>" + v.training.lines.map(l => "<li>" + esc(l) + "</li>").join("") + "</ul>" : "") +
      "</div>";
  }
  return html;
}

export function bind(){
  $("cl-tog").onclick = () => {
    open = !open;
    $("cl-tog").setAttribute("aria-expanded", open);
    $("cl-tog").setAttribute("aria-label", open ? "Collapse the cliffs panel" : "Expand the cliffs panel");
    $("cl-tog").innerHTML = open ? "&#9662;" : "&#9652;";
    commit();
  };
  $("cl-form").onsubmit = ev => { ev.preventDefault(); apply(); };
  $("cl-result").onclick = ev => {
    const b = ev.target.closest("[data-pair]");
    if (b) select(b.dataset.pair);
  };
  $("cl-compare").onclick = ev => { if (ev.target.closest("#cl-cancel")) cancelCompare(); };
  $("cl-compare").onchange = ev => {
    if (ev.target.id === "cl-model"){ models = Object.assign({}, models, {choice: ev.target.value}); commit(); }
  };
}
