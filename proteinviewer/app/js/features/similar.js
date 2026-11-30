/* "Similar molecules" in the detail of the selected ligand: its nearest neighbours in the
   dataset, each with what was measured and predicted for it, and a summary over the
   comparable ones. The logic that can be wrong -- what may be summarised, what a residual
   may be -- is the server's marking and model/similar.js, where it is tested.

   Fingerprints are prepared once per dataset, as a background job the server owns; this
   module starts them if they are missing, shows that it is waiting with a way to stop, and
   then asks for the molecule's neighbours. Only the newest question may change the screen.
   The section is appended to the detail that features/molecules.js draws; it never touches
   what that module draws. */

import {state, commit} from "../core/state.js";
import {$, esc, attr, setHTML} from "../core/dom.js";
import * as api from "../core/api.js";
import * as M from "../model/dataset.js";
import * as S from "../model/similar.js";
import * as P from "../model/prediction.js";
import {safeSvg} from "../model/svg.js";

const latest = M.makeLatest();
const kept = new Map();        /* answered questions, so stepping back to a ligand costs nothing */
const KEEP = 30;
let cur = null;                /* {key, ticket, phase, view, error, message, jobId} */

const meta = () => state.dataset.ready;
const sleep = ms => new Promise(r => setTimeout(r, ms));

/* The question: this dataset, this row, and the columns of predictions it has now (a
   prediction arriving or going is a different answer). */
const keyOf = (ds, row) => ds.dataset_id + "|" + row.row_id + "|" + P.schemaKey(ds);

/* ---------------- asking ---------------- */

function begin(ds, row){
  const key = keyOf(ds, row);
  const have = kept.get(key);
  const ticket = latest.issue();
  cur = {key, ticket, phase: have ? "ready" : "computing", view: have || null, error: "",
         message: "Looking for the dataset’s fingerprints…", jobId: null};
  if (!have) run(cur, ds, row);
}

const alive = c => cur === c && latest.current(c.ticket);

async function run(c, ds, row){
  try{
    let next = S.afterStatus(await api.similarityStatus(ds.dataset_id));
    if (!alive(c)) return;
    if (next.do === "prepare"){
      c.message = S.waitingText(null); commit();
      next = S.afterPrepare(await api.similarityPrepare(ds.dataset_id));
      while (alive(c) && next.do === "poll"){
        c.jobId = next.id; commit();
        await sleep(S.POLL_MS);
        if (!alive(c)) return;
        const job = await api.similarityJob(next.id);
        c.message = S.waitingText(job);
        next = S.afterPrepare(job);
      }
      if (!alive(c)) return;
    }
    if (next.do === "unavailable"){ c.phase = "unavailable"; c.error = next.reason; return commit(); }
    if (next.do === "cancelled"){ c.phase = "cancelled"; return commit(); }
    if (next.do === "failed"){ c.phase = "error"; c.error = next.error; return commit(); }
    c.message = "Finding the neighbours…"; commit();
    const view = await api.similarityMolecule(S.requestBody(ds, row, S.DEFAULT_K));
    if (!alive(c)) return;
    kept.set(c.key, view);
    while (kept.size > KEEP) kept.delete(kept.keys().next().value);
    c.phase = "ready"; c.view = view;
  }catch(err){
    if (!alive(c)) return;
    c.phase = "error"; c.error = err.message;
  }
  commit();
}

function cancel(){
  const c = cur;
  if (!c || c.phase !== "computing") return;
  latest.issue();                               /* whatever it was waiting for no longer matters */
  c.phase = "cancelled";
  if (c.jobId) api.similarityCancel(c.jobId).catch(() => {});
  commit();
}

function retry(){
  const ds = meta(), row = state.mol.sel;
  if (!ds || !row) return;
  kept.delete(keyOf(ds, row));
  begin(ds, row);
  commit();
}

/* Open a neighbour: the page's own row when it is on the page, else the row asked for by its id,
   so it opens whatever the page and the filter show now. */
async function pick(rowId){
  const ds = meta();
  if (!ds) return;
  let row = S.rowOnPage(state.mol.page, rowId);
  if (!row){
    const ticket = pickLatest.issue();
    try{
      const page = await api.datasetRows(S.rowBody(ds.dataset_id, rowId));
      if (!pickLatest.current(ticket) || !meta() || meta().dataset_id !== ds.dataset_id) return;
      row = page.rows[0];
    }catch(err){
      if (cur){ cur.phase = "error"; cur.error = "Could not open that molecule: " + err.message; commit(); }
      return;
    }
  }
  if (row){ state.mol.sel = row; commit(); }
}
const pickLatest = M.makeLatest();

/* ---------------- view ---------------- */

export function render(st){
  const ds = st.dataset.ready, row = st.mol.sel, detail = $("mol-detail");
  if (!ds || !row || detail.hidden){ cur = null; return; }
  if (!cur || cur.key !== keyOf(ds, row)) begin(ds, row);
  let box = detail.querySelector("#mol-similar");
  if (!box){
    box = document.createElement("section");
    box.id = "mol-similar"; box.className = "simsec"; box.setAttribute("aria-label", S.TITLE);
    detail.insertBefore(box, detail.lastElementChild);   /* above the source columns */
  }
  setHTML(box, section(cur, ds));
}

function section(c, ds){
  const head = "<h4 class='eyebrow'>" + esc(S.TITLE) + "</h4>";
  switch (c.phase){
    case "computing":
      return head + "<div class='simwait' role='status'>" + esc(c.message) +
        "</div><button class='btn' type='button' id='sim-cancel'>Cancel</button>";
    case "cancelled":
      return head + "<p class='snote'>Cancelled.</p><button class='btn' type='button' id='sim-retry'>Find the neighbours</button>";
    case "unavailable":
      return head + "<div class='why'>Similar molecules are not available: " + esc(c.error) + "</div>";
    case "error":
      return head + "<div class='why' role='alert'>" + esc(c.error) + "</div><button class='btn' type='button' id='sim-retry'>Try again</button>";
    default: return head + body(c.view, ds);
  }
}

function body(v, ds){
  if (v.status !== "ok" || !v.neighbours.length)
    return "<p class='snote'>" + esc(S.emptyText(v)) + "</p>" + (v.status === "ok" ? selfBlock(v, ds) : "");
  const sum = S.summary(v, ds);
  return "<p class='snote simhead'>" + esc(S.headerText(v)) + "</p>" +
    (v.below_threshold ? "<p class='why'>" + esc(S.belowThresholdText(v)) + "</p>" : "") +
    selfBlock(v, ds) + summaryBlock(sum) +
    "<ol class='nbrs'>" + v.neighbours.map(n => neighbour(n, v, ds)).join("") + "</ol>";
}

function summaryBlock(s){
  if (!s.lines.length) return "";
  if (s.kind === "prompt") return "<p class='why simsum' data-kind='prompt'>" + esc(s.lines[0]) + "</p>";
  return "<div class='simsum' data-kind='" + attr(s.kind) + "'>" + s.lines.map(l => "<div>" + esc(l) + "</div>").join("") + "</div>";
}

function valuesHtml(structure, ds){
  return S.valueLines(structure, ds).map(l =>
    "<span class='nval mono" + (l.state === "exact" ? "" : " off") + "'" + (l.why ? " title='" + attr("not summarised: " + l.why) + "'" : "") + ">" +
    (l.row !== null ? "<span class='nrow'>row " + l.row + "</span> " : "") + esc(l.text) + "</span>").join("");
}

function predictionsHtml(structure){
  return S.predictionLines(structure).map(p => {
    if (p.error) return "<span class='npred mono'>" + esc(p.model) + ": no prediction (" + esc(p.error) + ")</span>";
    return "<span class='npred mono'>" + esc(p.model) + ": " + p.rows.map(r => esc(r.label) + " " + esc(r.text)).join("; ") +
      (p.residual ? "<br>prediction − measurement: " + esc(p.residual.text) + (p.residual.reason ? " (" + esc(p.residual.reason) + ")" : "") : "") + "</span>";
  }).join("");
}

function selfBlock(v, ds){
  const me = v.self;
  if (!me) return "";
  const vals = valuesHtml(me, ds), preds = predictionsHtml(me);
  if (!vals && !preds) return "";
  return "<div class='simself'><strong>This molecule</strong>" + vals + preds + "</div>";
}

function neighbour(n, v, ds){
  const drawing = n.smiles ? safeSvg(n.svg || "") : "";
  const ident = S.identityText(n);
  return "<li><button type='button' class='nbr' data-row='" + n.row_id + "' title='" + attr("Open " + n.label) + "'>" +
    "<span class='mdepict'>" + drawing + "</span>" +
    "<span class='ntext'><span class='mname'>" + esc(n.label) + "</span>" +
    "<span class='nsim mono'>similarity " + esc(S.similarityText(n.similarity)) + "</span>" +
    (ident ? "<span class='nid'>" + esc(ident) + "</span>" : "") +
    valuesHtml(n, ds) + predictionsHtml(n) + "</span></button></li>";
}

/* ---------------- controls ---------------- */

export function bind(){
  $("mol-detail").addEventListener("click", ev => {
    if (ev.target.closest("#sim-cancel")) return cancel();
    if (ev.target.closest("#sim-retry")) return retry();
    const b = ev.target.closest("button.nbr");
    if (b) pick(+b.dataset.row);
  });
}
