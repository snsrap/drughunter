/* Why the chosen model predicts what it does for the selected ligand: a button beside the
   inspector opens a view that takes the place of the cards -- the atom map and its scale on the
   left, the accounting of the margin on the right -- with the ligand's neighbours a button away.

   Asked only for the one row, only when the button is pressed -- never for a page or the
   dataset. An answer is kept under the dataset, row and model it is for, so stepping back to a
   ligand shows it again, and it is shown only for those: select another row or model and it
   paints nothing of the old one. What is said, and how,
   is model/explain.js's and testable. Everything the server sends goes through esc(); the
   drawing goes through safeSvg(). */

import {state, commit} from "../core/state.js";
import {$, esc, attr, setHTML} from "../core/dom.js";
import * as api from "../core/api.js";
import * as X from "../model/explain.js";
import {makeLatest} from "../model/dataset.js";
import {safeSvg} from "../model/svg.js";
import * as predict from "./predict.js";

const latest = makeLatest();
/* What is being asked, or has just failed. A finished answer is not here: it is in `cache`, under
   the dataset, row and model it is for, so it can be shown again without asking. */
let task = {target: null, status: "idle", error: ""};
const cache = new Map();             /* cacheKey -> {ex, cls}: the explanations seen on this page */
let seenLoads = 0;
let open = false;                    /* the inspector view, which takes the place of the cards */
let showIdx = false, showNote = false;
const sections = new Set();          /* which <details> are open, kept across redraws */

const info = err => ({message: err && err.message, status: err && err.status, stale: err instanceof api.StaleServerError});

async function ask(){
  const ds = state.dataset.ready, row = state.mol.sel, pick = predict.chosen();
  if (!ds || !row || !X.canExplain(ds, row, pick.id, pick.option).ok) return;
  const ticket = latest.issue();
  const target = {dataset: ds.dataset_id, row: row.row_id, experiment: pick.id};
  task = {target, status: "loading", error: ""};
  commit();
  try{
    const ex = await api.explainRow(X.requestBody(ds, row, pick.id));
    /* Whatever the answer is for, it is kept under that: asking again for it costs nothing. */
    X.remember(cache, X.cacheKey(target), {ex, cls: undefined});
    /* Stepped away and back meanwhile: the answer is kept, so draw it rather than the button. */
    if (!latest.current(ticket)){ commit(); return; }
    task = {target: null, status: "idle", error: ""};
  }catch(err){
    if (!latest.current(ticket)) return;
    task = {target, status: "error", error: X.errorText(info(err))};
  }
  commit();
}

/* What is open now decides what may be shown. */
function current(){
  /* A model may have been replaced under the same id since the list was last read, so what was
     explained is not trusted across a reload of the list. */
  const loads = predict.modelListLoads();
  if (loads !== seenLoads){ seenLoads = loads; cache.clear(); }
  const ds = state.dataset.ready, row = state.mol.sel, pick = predict.chosen();
  const now = ds && row ? {dataset: ds.dataset_id, row: row.row_id, experiment: pick.id} : null;
  if (task.target && !X.sameTarget(task.target, now)){
    latest.issue();
    task = {target: null, status: "idle", error: ""};
  }
  if (!now) open = false;
  const entry = now && pick.id ? cache.get(X.cacheKey(now)) : undefined;
  return {ds, row, pick, entry};
}

/* Leave the inspector: the cards come back, on the ligand last looked at. */
function closeInspector(){
  open = false;
  commit();
  const picked = document.querySelector("#mol-grid .mcard[aria-pressed=true]");
  if (picked && picked.scrollIntoView) picked.scrollIntoView({block: "nearest"});
}

function step(delta){
  const row = state.mol.sel, page = state.mol.page;
  if (!row || !page) return;
  const at = X.position(page.rows, row.row_id), to = delta < 0 ? at.prev : at.next;
  if (to){ state.mol.sel = to; commit(); }
}

export function render(st){
  const box = $("ex-panel"), {ds, row, pick, entry} = current();
  box.hidden = !ds || !row || !st.mol.query;
  $("mol-body").classList.toggle("inspecting", open && !box.hidden);
  if (box.hidden){ setHTML(box, ""); return; }
  const gate = X.canExplain(ds, row, pick.id, pick.option);
  const loading = task.status === "loading";
  const go = "<button class='btn solid' type='button' id='ex-go'" + (gate.ok && !loading ? "" : " disabled") + ">" +
    (entry ? "Show the explanation" : "Explain this prediction") + "</button>";
  const problems = (gate.reason ? "<p class='pdbq-msg'>" + esc(gate.reason) + "</p>" : "") +
    (task.status === "error" ? "<div class='tfail' role='alert'>" + esc(task.error) + "</div>" : "");
  let html;
  if (!open){
    html = "<h3>Why this prediction?</h3><p class='snote'>Explains the chosen model's prediction for this one ligand. " +
      "Nothing is computed for the rest of the dataset.</p>" + go + problems;
  }else{
    const at = X.position(st.mol.page && st.mol.page.rows, row.row_id);
    const head = "<div class='ihd'><h3>Why this prediction? <span class='aside'>" + esc(row.label || "") +
      (at.i >= 0 ? " · " + (at.i + 1) + " of " + at.n + " on this page" : "") + "</span></h3><span class='ibtns'>" +
      "<button class='btn' type='button' id='ex-prev'" + (at.prev ? "" : " disabled") + ">&larr; Previous</button>" +
      "<button class='btn' type='button' id='ex-next'" + (at.next ? "" : " disabled") + ">Next &rarr;</button>" +
      "<button class='btn' type='button' id='ex-close'>Close</button></span></div>";
    if (entry){
      const cls = X.pickClass(entry.ex, entry.cls);
      html = head + result(entry.ex, cls);
    }else if (loading){
      html = head + "<p class='tline' aria-busy='true'><span class='tstate'>Explaining</span> reading the model…</p>";
    }else{
      html = head + "<div class='iask'><p class='snote'>Nothing has been asked for this ligand and model yet. " +
        "Only this one ligand is explained.</p>" + go + problems + "</div>";
    }
  }
  setHTML(box, html);
}

const BAR = "<span class='track' aria-hidden='true'><span class='mid'></span>";
function barCell(r, colors){
  if (r.bar === null) return "<td class='bar'></td>";
  const w = Math.abs(r.bar) * 50, neg = r.bar < 0;
  return "<td class='bar'>" + BAR + "<span class='fill' style='width:" + w.toFixed(1) + "%;" + (neg ? "right:50%;" : "left:50%;") +
    "background:" + attr(neg ? colors.negative : colors.positive) + "'></span></span></td>";
}

const section = (id, title, rows) => "<details data-sec='" + id + "'" + (sections.has(id) ? " open" : "") + "><summary>" + esc(title) +
  " <span class='aside'>" + rows.length + "</span></summary><table class='mono'>" + rows.join("") + "</table></details>";

function result(ex, cls){
  const acc = X.accounting(ex, cls), lg = X.legend(ex, cls), flags = X.allocationFlags(cls), colors = cls.atom_scale.colors;
  const picker = ex.kind === "multiclass"
    ? "<label class='fld'><span class='eyebrow'>Class explained</span><select id='ex-class'>" +
      ex.classes.map(c => "<option value='" + attr(c.class) + "'" + (c.class === cls.class ? " selected" : "") + ">" + esc(c.class) + "</option>").join("") + "</select></label>"
    : "";
  const drawing = safeSvg(cls.svg || "");
  const map = "<section class='icol imap'>" +
    "<p class='ipred'>" + esc(X.predictionText(ex, cls)) + "</p>" + picker +
    (drawing ? "<span class='exmap" + (showIdx ? " idx" : "") + "' role='img' aria-label='The molecule with each atom coloured by its contribution'>" + drawing + "</span>"
             : "<p class='pdbq-msg'>The drawing could not be made.</p>") +
    "<div class='exlegend' style='background:" + attr(lg.gradient) + "' role='img' aria-label='Colour scale: " + attr(lg.min + " to " + lg.max + " " + lg.unit) + "'></div>" +
    "<div class='exticks mono'><span>" + esc(lg.min) + "</span><span>0 " + esc(lg.unit) + "</span><span>" + esc(lg.max) + "</span></div>" +
    "<div class='exticks'><span>" + esc(lg.negative) + "</span><span>" + esc(lg.positive) + "</span></div>" +
    (drawing ? "<label class='chk'><input type='checkbox' id='ex-idx'" + (showIdx ? " checked" : "") + "> Show atom numbers</label>" : "") +
    "</section>";
  const numbers = "<section class='icol inum'>" +
    "<p class='snote'>" + esc(X.scaleText(ex)) + "</p>" +
    "<table class='mono acct'><thead><tr><th>Accounting of the margin</th><th>" + esc(acc.unit) + "</th><th class='bar'>size, sign</th></tr></thead><tbody>" +
    acc.rows.map(r => "<tr><th>" + esc(r.label) + "</th><td>" + esc(r.text) + "</td>" + barCell(r, colors) + "</tr>").join("") +
    "<tr class='total'><th>= Raw margin</th><td>" + esc(acc.totalText) + "</td><td class='bar'>" + esc(X.marginText(ex, cls)) + "</td></tr></tbody></table>" +
    section("fragments", "Fragments (atom terms only)", X.fragmentRows(cls).map(f =>
      "<tr><th title='" + attr("atoms " + f.atoms) + "'>" + esc(f.kind) + " " + esc(f.smiles) + "</th><td>" + esc(f.text) + "</td></tr>")) +
    section("descriptors", "Whole-molecule descriptors", X.descriptorRows(cls).map(d =>
      "<tr><th>" + esc(d.name) + " = " + esc(d.valueText) + "</th><td>" + esc(d.text) + "</td></tr>")) +
    section("atoms", "Strongest atoms", X.atomRows(cls).map(a =>
      "<tr><th>atom " + esc(String(a.atom)) + "</th><td>" + esc(a.text) + "</td></tr>")) +
    "<p class='snote'>" + esc(X.scaffoldText(ex)) + "</p>" +
    "<p class='snote'>How the bits are allocated <button class='info' type='button' id='ex-note-tog' aria-expanded='" + showNote + "' aria-controls='ex-note' aria-label='About how fingerprint bits are allocated to atoms'>i</button></p>" +
    "<p class='tip' id='ex-note'" + (showNote ? "" : " hidden") + ">" + esc(X.ALLOCATION_NOTE) + " In this molecule " + esc(String(flags.repeated)) + " bit(s) repeat an environment and " + esc(String(flags.collision)) +
    " may be hash collisions; " + esc(String(flags.absentBits)) + " absent bit(s) carry a value but have no atoms.</p>" +
    "<p class='snote'>Cache: " + esc(ex.cache || "") + ".</p>" +
    "</section>";
  return "<p class='exwarn'><strong>" + esc(X.DISCLAIMER) + "</strong></p><div class='ibody'>" + map + numbers + "</div>";
}

/* Open the explanation of the selected ligand: shown if it was asked for already, else asked. */
function explainSelected(){
  const {ds, row, pick, entry} = current();
  /* Nothing to open when it cannot be asked for, and nothing to send twice while it is being asked. */
  if (!row || (!entry && (task.status === "loading" || !X.canExplain(ds, row, pick.id, pick.option).ok))) return;
  open = true;
  if (current().entry) commit(); else ask();
}

export function bind(){
  const box = $("ex-panel");
  $("mol-grid").addEventListener("dblclick", ev => {
    const b = ev.target.closest(".mcard"), page = state.mol.page;
    const row = b && page && page.rows.find(r => r.row_id === +b.dataset.row);
    if (!row) return;
    state.mol.sel = row;
    explainSelected();
  });
  document.addEventListener("keydown", ev => {
    if (!state.mol.sel || ev.repeat || document.querySelector("dialog[open], .mol.closed")) return;
    const t = ev.target;
    const what = X.navKey({key: ev.key, ctrlKey: ev.ctrlKey, metaKey: ev.metaKey, altKey: ev.altKey, shiftKey: ev.shiftKey,
      tag: t && t.tagName, editable: !!(t && t.isContentEditable)});
    if (!what) return;
    if (what === "close" && !open) return;
    ev.preventDefault();
    if (what === "prev") step(-1);
    else if (what === "next") step(1);
    else if (what === "close") closeInspector();
    else if (!open) explainSelected();
  });
  box.onclick = ev => {
    const hit = id => ev.target.closest("#" + id);
    if (hit("ex-go")) explainSelected();
    else if (hit("ex-close")) closeInspector();
    else if (hit("ex-prev")) step(-1);
    else if (hit("ex-next")) step(1);
    else if (hit("ex-note-tog")){
      showNote = !showNote;
      $("ex-note").hidden = !showNote;
      $("ex-note-tog").setAttribute("aria-expanded", showNote);
    }
  };
  /* A tick box and the <details> change in place: redrawing the panel would close what was opened. */
  box.onchange = ev => {
    if (ev.target.id === "ex-class"){
      const e = current().entry;
      if (e){ e.cls = ev.target.value; commit(); }
    }else if (ev.target.id === "ex-idx"){
      showIdx = ev.target.checked;
      const m = box.querySelector(".exmap");
      if (m) m.classList.toggle("idx", showIdx);
    }
  };
  box.addEventListener("toggle", ev => {
    const id = ev.target.dataset && ev.target.dataset.sec;
    if (id) ev.target.open ? sections.add(id) : sections.delete(id);
  }, true);
}
