/* Why the chosen model predicts what it does for the selected ligand: a button in the
   inspector, then the atom map, the accounting of the margin, fragments and descriptors.

   Asked only for the one row in the inspector, only when the button is pressed -- never for a
   page or the dataset -- and the answer is believed only for the dataset, row and model it was
   asked for: select another row or model meanwhile and it paints nothing. What is said, and how,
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
let task = {target: null, status: "idle", ex: null, error: "", cls: undefined};

const info = err => ({message: err && err.message, status: err && err.status, stale: err instanceof api.StaleServerError});

async function ask(){
  const ds = state.dataset.ready, row = state.mol.sel, pick = predict.chosen();
  if (!ds || !row || !X.canExplain(ds, row, pick.id, pick.option).ok) return;
  const ticket = latest.issue();
  const target = {dataset: ds.dataset_id, row: row.row_id, experiment: pick.id};
  task = {target, status: "loading", ex: null, error: "", cls: undefined};
  commit();
  try{
    const ex = await api.explainRow(X.requestBody(ds, row, pick.id));
    if (!latest.current(ticket)) return;
    task = {target, status: "ready", ex, error: "", cls: undefined};
  }catch(err){
    if (!latest.current(ticket)) return;
    task = {target, status: "error", ex: null, error: X.errorText(info(err)), cls: undefined};
  }
  commit();
}

/* What is open now decides what may be shown. */
function current(){
  const ds = state.dataset.ready, row = state.mol.sel, pick = predict.chosen();
  const now = ds && row ? {dataset: ds.dataset_id, row: row.row_id, experiment: pick.id} : null;
  if (task.target && !X.sameTarget(task.target, now)){
    latest.issue();
    task = {target: null, status: "idle", ex: null, error: "", cls: undefined};
  }
  return {ds, row, pick};
}

export function render(st){
  const box = $("ex-panel"), {ds, row, pick} = current();
  box.hidden = !ds || !row || !st.mol.query;
  if (box.hidden){ setHTML(box, ""); return; }
  const gate = X.canExplain(ds, row, pick.id, pick.option);
  let html = "<h3>Why this prediction?</h3>";
  if (task.status === "idle" || task.status === "error"){
    html += "<p class='snote'>Explains the chosen model's prediction for this one ligand. Nothing is computed for the rest of the dataset.</p>" +
      "<button class='btn solid' type='button' id='ex-go'" + (gate.ok ? "" : " disabled") + ">Explain this prediction</button>" +
      (gate.reason ? "<p class='pdbq-msg'>" + esc(gate.reason) + "</p>" : "") +
      (task.error ? "<div class='tfail' role='alert'>" + esc(task.error) + "</div>" : "");
  }else if (task.status === "loading"){
    html += "<p class='tline' aria-busy='true'><span class='tstate'>Explaining</span> reading the model…</p>";
  }else{
    html += result(task.ex, X.pickClass(task.ex, task.cls));
  }
  setHTML(box, html);
}

function result(ex, cls){
  const acc = X.accounting(ex, cls), lg = X.legend(ex, cls), flags = X.allocationFlags(cls);
  const picker = ex.kind === "multiclass"
    ? "<label class='fld'><span class='eyebrow'>Class explained</span><select id='ex-class'>" +
      ex.classes.map(c => "<option value='" + attr(c.class) + "'" + (c.class === cls.class ? " selected" : "") + ">" + esc(c.class) + "</option>").join("") + "</select></label>"
    : "";
  const drawing = safeSvg(cls.svg || "");
  return "<p class='exwarn'><strong>" + esc(X.DISCLAIMER) + "</strong></p>" +
    "<p>" + esc(X.predictionText(ex, cls)) + "</p>" + picker +
    "<p class='snote'>" + esc(X.scaleText(ex)) + " Raw margin: " + esc(X.marginText(ex, cls)) + ".</p>" +
    (drawing ? "<span class='exmap' role='img' aria-label='The molecule with each atom coloured by its contribution'>" + drawing + "</span>"
             : "<p class='pdbq-msg'>The drawing could not be made.</p>") +
    "<div class='exlegend' style='background:" + attr(lg.gradient) + "' role='img' aria-label='Colour scale: " + attr(lg.min + " to " + lg.max + " " + lg.unit) + "'></div>" +
    "<div class='exticks mono'><span>" + esc(lg.min) + "</span><span>0 " + esc(lg.unit) + "</span><span>" + esc(lg.max) + "</span></div>" +
    "<div class='exticks'><span>" + esc(lg.negative) + "</span><span>" + esc(lg.positive) + "</span></div>" +
    "<h4 class='eyebrow'>Accounting of the margin</h4><table class='mono'>" +
    acc.rows.map(r => "<tr><th>" + esc(r.label) + "</th><td>" + esc(r.text) + "</td></tr>").join("") +
    "<tr class='total'><th>= Raw margin</th><td>" + esc(acc.totalText) + "</td></tr></table>" +
    "<h4 class='eyebrow'>Fragments (atom terms only)</h4><table class='mono'>" +
    X.fragmentRows(cls).map(f => "<tr><th title='" + attr("atoms " + f.atoms) + "'>" + esc(f.kind) + " " + esc(f.smiles) + "</th><td>" + esc(f.text) + "</td></tr>").join("") + "</table>" +
    "<h4 class='eyebrow'>Whole-molecule descriptors</h4><table class='mono'>" +
    X.descriptorRows(cls).map(d => "<tr><th>" + esc(d.name) + " = " + esc(d.valueText) + "</th><td>" + esc(d.text) + "</td></tr>").join("") + "</table>" +
    "<h4 class='eyebrow'>Strongest atoms</h4><table class='mono'>" +
    X.atomRows(cls).map(a => "<tr><th>atom " + esc(String(a.atom)) + "</th><td>" + esc(a.text) + "</td></tr>").join("") + "</table>" +
    "<p class='snote'>" + esc(X.ALLOCATION_NOTE) + " In this molecule " + esc(String(flags.repeated)) + " bit(s) repeat an environment and " + esc(String(flags.collision)) +
    " may be hash collisions; " + esc(String(flags.absentBits)) + " absent bit(s) carry a value but have no atoms.</p>" +
    "<p class='snote'>" + esc(X.scaffoldText(ex)) + "</p>" +
    "<p class='snote'>Cache: " + esc(ex.cache || "") + ".</p>";
}

export function bind(){
  $("ex-panel").onclick = ev => { if (ev.target.closest("#ex-go")) ask(); };
  $("ex-panel").onchange = ev => {
    if (ev.target.id === "ex-class"){ task = Object.assign({}, task, {cls: ev.target.value}); commit(); }
  };
}
