/* The series view: the open dataset's molecules grouped by Bemis-Murcko scaffold, per-series
   statistics, and, for a series opened from the list, its R-group table.

   Like the dataset summary it needs the dataset and nothing else. `follow` (registered ahead of
   the views) notices which dataset is ready and asks the server once for its series; opening a
   series asks for its decomposition. Everything the server sends is text or an RDKit drawing,
   so text goes through esc()/attr() and drawings through safeSvg(). What a number says, which
   state a group is in and how a cell is shaded is model/series.js's, and testable. */

import {commit} from "../core/state.js";
import {$, esc, attr, setHTML} from "../core/dom.js";
import * as api from "../core/api.js";
import * as S from "../model/series.js";
import {safeSvg} from "../model/svg.js";
import {makeLatest} from "../model/dataset.js";

const latestList = makeLatest();
const latestTable = makeLatest();
let task = S.idleTask();          /* the list: {id: dataset id, status, data, error} */
let minSize = 3;
let opened = null;                /* {scaffold, assay} of the series whose table is asked for */
let table = S.idleTask();         /* the table: id is S.tableKey(...) */
let sort = {key: null, dir: "asc"};
let open = true;

/* ---------------- loading ---------------- */

export function follow(st){
  const id = st.dataset.ready ? st.dataset.ready.dataset_id : null;
  if (id === task.id) return;
  opened = null; table = S.idleTask(); sort = {key: null, dir: "asc"};
  task = S.startTask(id);
  if (id) loadList(id);
}

async function loadList(id){
  const ticket = latestList.issue();
  let data = null, error = null;
  try{ data = await api.datasetSeries(id, minSize); }
  catch(err){ error = S.errorText(err.message); }
  if (!latestList.current(ticket)) return;
  task = error === null ? S.finishTask(task, id, data) : S.failTask(task, id, error);
  commit();
}

async function loadTable(){
  if (!opened || !task.id) return;
  const key = S.tableKey(task.id, opened.scaffold, minSize, opened.assay);
  table = S.startTask(key);
  const ticket = latestTable.issue();
  let data = null, error = null;
  try{ data = await api.datasetSeriesRgroups({dataset_id: task.id, scaffold: opened.scaffold,
                                              min_size: minSize, assay: opened.assay || undefined}); }
  catch(err){ error = S.errorText(err.message); }
  if (!latestTable.current(ticket)) return;
  table = error === null ? S.finishTask(table, key, data) : S.failTask(table, key, error);
  commit();
}

/* ---------------- view ---------------- */

export function render(st){
  const ds = st.dataset.ready;
  $("ser-panel").hidden = !ds;
  if (!ds) return;
  const view = S.panelState(task), ready = view.kind === "ready";
  $("ser-panel").classList.toggle("closed", !open);
  $("ser-n").textContent = ready ? S.groupViews(task.data).filter(g => g.kind === "series").length + " series" : "";
  $("ser-body").setAttribute("aria-busy", view.kind === "loading");
  setHTML($("ser-msg"), view.kind === "loading" ? "Grouping by scaffold…" : "");
  if ($("ser-min").value !== String(minSize)) $("ser-min").value = String(minSize);
  setHTML($("ser-body"), view.kind === "error" ? failure(view.message) : ready ? answer(task.data) : "");
}

const failure = message =>
  "<div class='sfail' role='alert'><span>" + esc(message) + "</span>" +
  "<button class='btn' type='button' id='ser-retry'>Try again</button></div>";

const drawing = svg => safeSvg(svg || "");

function answer(d){
  const groups = S.groupViews(d);
  return "<p class='snote'>" + esc(S.reconcileText(d)) + "</p>" +
    "<p class='snote'>" + esc(S.SPREAD_LEGEND) + "</p>" +
    (S.omittedText(d) ? "<p class='snote'>" + esc(S.omittedText(d)) + "</p>" : "") +
    "<div class='sergroups'>" + groups.map(groupCard).join("") + "</div>" +
    "<div id='ser-table-wrap'>" + tableBlock() + "</div>";
}

function groupCard(g){
  const isOpen = opened && opened.scaffold === g.id && g.kind === "series";
  const head = "<div class='serhd'><div class='serdraw' aria-hidden='true'>" + drawing(g.svg) + "</div><div>" +
    "<div class='sername" + (g.kind === "series" ? " mono" : "") + "'>" + esc(g.title) + "</div>" +
    "<div class='sersize'>" + esc(g.size) + "</div>" +
    (g.kind === "other" ? "<span class='serflag'>not a chemical series</span>" : "") +
    (g.kind === "empty" ? "<span class='serflag'>no R-group table: no ring to decompose against</span>" : "") +
    "</div></div>";
  let body = "";
  if (g.kind === "other"){
    body = "<p class='snote'>" + esc(g.note) + "</p><ul class='serother'>" +
      g.scaffolds.map(s => "<li><span class='mono'>" + esc(s.scaffold) + "</span> " + esc(s.text) + "</li>").join("") +
      "</ul>" + (g.truncated ? "<p class='snote'>Only the largest are listed; the counts above are complete.</p>" : "");
  } else body = statsBlock(g.stats);
  const action = g.kind === "series"
    ? (g.decomposable
      ? "<button class='btn' type='button' data-open='" + attr(g.id) + "' aria-pressed='" + !!isOpen + "'>" +
        (isOpen ? "Hide R-group table" : "R-group table") + "</button>"
      : "<span class='snote'>" + esc(g.reason) + "</span>")
    : "";
  return "<article class='sercard" + (g.kind !== "series" ? " " + g.kind : "") + "'>" + head + body + action + "</article>";
}

function statsBlock(v){
  if (v.kind === "none" || v.kind === "prompt")
    return "<p class='serprompt" + (v.kind === "prompt" ? " warn" : "") + "' role='note'>" + esc(v.message) + "</p>";
  const per = v.assays.map(a => {
    const name = a.name ? "<div class='serassay'>assay " + esc(a.name) + "</div>" : "";
    const cells = a.cells.map(c => "<div><dt>" + esc(c[0]) + "</dt><dd class='mono'>" + esc(c[1]) + "</dd></div>").join("");
    return name + "<div class='sername'>n = " + esc(String(a.n)) + " " + (v.kind === "classification" ? "labelled" : "exact") +
      " compound" + (a.n === 1 ? "" : "s") + "</div>" +
      (cells ? "<dl class='sstats'>" + cells + "</dl>" : "") +
      (a.majority ? "<div class='snote'>" + esc(a.majority) + "</div>" : "") +
      (a.best ? "<div class='serbest'>" + esc(a.best) + "</div>" : "") +
      (a.note ? "<div class='snote'>" + esc(a.note) + "</div>" : "");
  }).join("");
  return per + (v.unassigned ? "<div class='snote'>" + esc(v.unassigned) + "</div>" : "") +
    (v.direction ? "<div class='snote'>No “best” label: " + esc(v.direction) + ".</div>" : "");
}

/* ---------------- the R-group table ---------------- */

function tableBlock(){
  if (!opened) return "";
  const v = S.panelState(table);
  const head = "<h3 class='eyebrow'>R-group table <span class='mono'>" + esc(opened.scaffold) + "</span></h3>";
  if (v.kind === "loading") return head + "<p class='snote' role='status'>Decomposing…</p>";
  if (v.kind === "error")
    return head + "<div class='sfail' role='alert'><span>" + esc(v.message) + "</span></div>";
  if (v.kind !== "ready") return "";
  const t = table.data;
  const cols = S.columns(t);
  const rows = S.sortRows(t, sort.key, sort.dir);
  const range = S.valueRange(t), classes = S.tableClasses(t);
  const th = c => "<th scope='col'" + (sort.key === c.key ? " aria-sort='" + (sort.dir === "desc" ? "descending" : "ascending") + "'" : "") + ">" +
    "<button class='serth' type='button' data-sort='" + attr(c.key) + "'>" + esc(c.label) +
    (sort.key === c.key ? (sort.dir === "desc" ? " ▾" : " ▴") : "") + "</button></th>";
  const body = rows.map(r => "<tr><th scope='row' class='serstruct' title='" + attr(r.smiles) + "'>" +
    esc("row " + r.row_ids.join(", ") + (r.row_ids.length > 1 ? " (replicates)" : "")) + "</th>" +
    cols.map(c => cell(c, r, t, range, classes)).join("") + "</tr>").join("");
  return head +
    "<div class='sergrid'><div class='serdraw core'>" + drawing(t.core_svg) + "</div><div>" +
    "<div class='sername'>" + esc(String(t.n_compounds)) + " compounds · " + esc(String(t.rows.length)) + " decomposed" +
    (t.assay_shown ? " · assay " + esc(t.assay_shown) : "") + "</div>" +
    (t.assay_choices.length > 1 ? assayPicker(t) : "") +
    (S.boundText(t) ? "<p class='snote warn'>" + esc(S.boundText(t)) + "</p>" : "") +
    "</div></div>" +
    legend(S.legendView(t), classes) +
    "<div class='sertblwrap'><table class='sertbl'><thead><tr><th scope='col'>compound</th>" + cols.map(th).join("") +
    "</tr></thead><tbody>" + body + "</tbody></table></div>" +
    (t.substituents_undrawn ? "<p class='snote'>" + esc(String(t.substituents_undrawn)) +
      " substituents are shown as text only (the table's drawing limit).</p>" : "") +
    undecomposed(t) + predictionNotes(t);
}

function assayPicker(t){
  return "<label class='chk'>Assay <select id='ser-assay' aria-label='Assay shown in the table'>" +
    t.assay_choices.map(a => "<option value='" + attr(a) + "'" + (a === t.assay_shown ? " selected" : "") + ">" + esc(a) + "</option>").join("") +
    "</select></label>";
}

function cell(c, r, t, range, classes){
  if (c.kind === "rgroup"){
    const v = r.cells[c.point];
    if (v === null || v === undefined) return "<td class='sercell none'>—</td>";
    if (v === "H") return "<td class='sercell'><span class='serh' title='hydrogen: no substituent'>H</span></td>";
    const svg = t.substituents[v];
    return "<td class='sercell' title='" + attr(v) + "'>" + (svg ? drawing(svg) : "<span class='mono'>" + esc(v) + "</span>") + "</td>";
  }
  if (c.kind === "value"){
    const m = S.measurementCell(r, t, range, classes);
    const st = m.style ? " style='background:" + attr(m.style.background) + ";color:" + attr(m.style.color) + "'" : "";
    return "<td class='sercell val mono'" + st + " title='" + attr(m.title) + "'>" + esc(m.text) + "</td>";
  }
  const idx = t.rows.indexOf(r), block = t.predictions[c.set], pc = block.values[idx];
  if (c.kind === "prediction")
    return "<td class='sercell mono' title='" + attr(pc && pc.error ? pc.error : block.label) + "'>" + esc(S.predictionText(block, pc)) + "</td>";
  return "<td class='sercell mono' title='" + attr(pc && pc.residual_reason ? pc.residual_reason : "prediction minus measurement") + "'>" +
    esc(S.residualText(pc)) + "</td>";
}

function legend(l, classes){
  if (l.kind === "ramp")
    return "<div class='serlegend'><span class='mono'>" + esc(l.lo) + "</span><span class='serramp' aria-hidden='true'></span>" +
      "<span class='mono'>" + esc(l.hi) + "</span><span class='snote'>" + esc(l.text) + "</span></div>";
  if (l.kind === "classes")
    return "<div class='serlegend'>" + classes.map(c => {
      const col = S.classColor(c, classes);
      return "<span class='serchip' style='background:" + attr(col.background) + ";color:" + attr(col.color) + "'>" + esc(c) + "</span>";
    }).join("") + "<span class='snote'>" + esc(l.text) + "</span></div>";
  return "<p class='snote'>" + esc(l.text) + "</p>";
}

function undecomposed(t){
  if (!t.undecomposed.length) return "";
  return "<h4>Not decomposed (" + esc(String(t.undecomposed.length)) + ")</h4><ul class='serother'>" +
    t.undecomposed.map(u => "<li><span class='mono'>" + esc(u.smiles) + "</span> row " + esc(u.row_ids.join(", ")) +
      ": " + esc(u.reason) + "</li>").join("") + "</ul>";
}

function predictionNotes(t){
  const notes = (t.predictions || []).filter(p => p.kind === "regression" && p.residual_model_reason)
    .map(p => esc(p.label) + ": no residual (" + esc(p.residual_model_reason) + ")");
  return notes.length ? "<p class='snote'>" + notes.join("; ") + ". A prediction is only compared with a measurement when the model's target, transform and units match and the measurement is exact.</p>" : "";
}

/* ---------------- controls ---------------- */

export function bind(){
  $("ser-tog").onclick = () => {
    open = !open;
    $("ser-tog").setAttribute("aria-expanded", open);
    $("ser-tog").setAttribute("aria-label", open ? "Collapse the series panel" : "Expand the series panel");
    $("ser-tog").innerHTML = open ? "&#9662;" : "&#9652;";
    commit();
  };
  $("ser-min").onchange = () => {
    minSize = parseInt($("ser-min").value, 10) || 3;
    opened = null; table = S.idleTask();
    if (task.id){ const id = task.id; task = S.startTask(id); loadList(id); }
    commit();
  };
  $("ser-body").onclick = ev => {
    if (ev.target.closest("#ser-retry")){
      if (task.id){ const id = task.id; task = S.startTask(id); loadList(id); commit(); }
      return;
    }
    const open_ = ev.target.closest("[data-open]");
    if (open_){
      const scaffold = open_.getAttribute("data-open");
      opened = opened && opened.scaffold === scaffold ? null : {scaffold, assay: null};
      sort = {key: null, dir: "asc"};
      if (opened) loadTable(); else table = S.idleTask();
      commit();
      return;
    }
    const th = ev.target.closest("[data-sort]");
    if (th){
      const key = th.getAttribute("data-sort");
      sort = sort.key === key ? {key, dir: sort.dir === "asc" ? "desc" : "asc"} : {key, dir: "asc"};
      commit();
    }
  };
  $("ser-body").onchange = ev => {
    if (ev.target.id === "ser-assay" && opened){ opened.assay = ev.target.value; loadTable(); commit(); }
  };
}
