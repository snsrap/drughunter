/* The chemical-space map: every structurally eligible molecule of the open dataset as a point,
   laid out by the server from its prepared fingerprints and linked to the molecule grid.

   Hover shows the structure (every molecule at an overlapping position is listed); a click, or
   Enter on the focused point, opens the same row the grid's card opens; the grid's filter dims
   the points it excludes and removes none. The layout and the colours are separate answers
   (the colour follows the choice of target, prediction or residual, and a model's colours
   never stand in for another's). What is placed where and what the legend says is
   model/space.js's, and tested. The panel is closed until it is opened: nothing is prepared
   or laid out for a dataset whose map is never looked at. */

import {state, commit} from "../core/state.js";
import {$, esc, attr, setMsg, note, fault, setHTML} from "../core/dom.js";
import * as api from "../core/api.js";
import * as M from "../model/dataset.js";
import * as S from "../model/space.js";
import {safeSvg} from "../model/svg.js";

const latest = {layout: M.makeLatest(), colour: M.makeLatest(), match: M.makeLatest()};
const idle = id => ({id, phase: "idle", layout: null, error: null, rowOf: null, geom: null});
let task = idle(null);
let open = false;
let choice = "target";              /* the colouring chosen: an option's value */
let colour = null, colourKey = null, colourError = null;
let matched = null, matchKey = null;      /* a Set of point indices, or null: every point */
let hover = [], focus = -1, tip = null;
let drawn = "";                      /* what the canvas shows now, so it is redrawn only when it changes */
const rows = new Map();              /* row id -> the row (with its drawing), for tooltips and selection */
let optionsFor = "";

const ds = () => state.dataset.ready;
const R = 4.5, HIT = 8, PAD = 14;

/* ---------------- loading: fingerprints -> layout -> colours and match ---------------- */

/* Runs on every commit, ahead of the views: follow the open dataset, and ask for whatever the
   open panel is missing. Nothing here commits; each answer does when it arrives. */
export function follow(st){
  const d = st.dataset.ready, id = d ? d.dataset_id : null;
  if (id !== task.id){
    task = idle(id); colour = colourKey = colourError = matched = matchKey = null;
    hover = []; focus = -1; tip = null; drawn = ""; rows.clear();
    Object.values(latest).forEach(l => l.issue());
  }
  if (!d || !open) return;
  if (task.phase === "idle") return start(id);
  if (task.phase !== "ready") return;
  const opts = S.colourOptions(d), opt = opts.find(o => o.value === S.keepOption(opts, choice));
  if (opt.mode !== "none" && S.colourRequestKey(task.layout.key, opt) !== colourKey) loadColour(opt);
  if (opt.mode === "none" && colourKey !== "none"){ colourKey = "none"; colour = null; colourError = null; }
  const mk = task.layout.key + "|" + S.filterKey(st.mol.query) + "|" + (d.predictions || []).map(p => p.key).join(",");
  if (mk !== matchKey) loadMatch(mk, st.mol.query);
}

async function start(id){
  const ticket = latest.layout.issue();
  task = {...idle(id), phase: "preparing"};
  try{
    let job = await api.similarityPrepare(id);
    while (!S.isTerminal(job.state)){
      await new Promise(r => setTimeout(r, S.POLL_MS));
      if (!latest.layout.current(ticket)) return;
      commit();
      job = await api.similarityJob(job.id);
    }
    if (!latest.layout.current(ticket)) return;
    const bad = S.prepareFailure(job);
    if (bad) throw new Error(bad);
    task = {...task, phase: "laying"};
    commit();
    const layout = await api.spaceLayout(id);
    if (!latest.layout.current(ticket)) return;
    task = {...task, phase: "ready", layout};
    if (layout.status === "ok"){
      task.rowOf = S.rowIndex(layout);
    }
  }catch(err){
    if (!latest.layout.current(ticket)) return;
    task = {...task, phase: "error", error: err.message};
  }
  commit();
}

async function loadColour(opt){
  const ticket = latest.colour.issue(), key = S.colourRequestKey(task.layout.key, opt);
  colourKey = key; colour = null; colourError = null;     /* nothing is shown under another colouring's legend */
  let got = null, error = null;
  try{
    got = await api.spaceColour({dataset_id: task.id, layout: task.layout.key, mode: opt.mode, prediction_set: opt.set});
  }catch(err){ error = err.message; }
  if (!latest.colour.current(ticket)) return;
  colour = got; colourError = error;
  commit();
}

async function loadMatch(key, query){
  const ticket = latest.match.issue();
  matchKey = key;
  if (!query || !query.filters.length){ matched = null; return; }
  let got = null;
  try{
    got = await api.spaceMatch({dataset_id: task.id, layout: task.layout.key, filters: query.filters});
  }catch(err){ got = null; }
  if (!latest.match.current(ticket)) return;
  matched = got && !got.all ? new Set(got.matched) : null;
  commit();
}

/* One row with its drawing, cached: the tooltip and a click both need it. */
function getRow(rid){
  if (!rows.has(rid)){
    const id = task.id;
    rows.set(rid, api.datasetRows({dataset_id: id, offset: 0, limit: 1, depict: true,
      filters: [{key: "row_id", op: "eq", value: rid}]}).then(p => p.rows[0] || null).catch(() => { rows.delete(rid); return null; }));
  }
  return rows.get(rid);
}

/* The grid's own selection: the same row it opens when a card is clicked. A structure shared by
   several rows opens its lowest row id. */
async function select(i){
  const rid = task.layout.row_id[i], id = task.id;
  const row = await getRow(rid);
  if (!row || !ds() || ds().dataset_id !== id) return;
  state.mol.sel = row;
  commit();
}

/* ---------------- view ---------------- */
export function render(st){
  const d = st.dataset.ready, panel = $("map-panel");
  panel.hidden = !d;
  if (!d) return;
  panel.classList.toggle("closed", !open);
  $("map-tog").setAttribute("aria-expanded", open);
  $("map-tog").setAttribute("aria-label", open ? "Collapse the chemical-space map" : "Expand the chemical-space map");
  $("map-tog").innerHTML = open ? "&#9662;" : "&#9652;";
  const opts = S.colourOptions(d), sig = opts.map(o => o.value + o.label).join("|");
  if (sig !== optionsFor){
    optionsFor = sig;
    $("map-colour").innerHTML = opts.map(o => "<option value='" + attr(o.value) + "'>" + esc(o.label) + "</option>").join("");
  }
  choice = S.keepOption(opts, choice);
  $("map-colour").value = choice;
  $("map-colour").disabled = opts.length < 2;

  const lay = task.layout, ok = task.phase === "ready" && lay && lay.status === "ok";
  $("map-n").textContent = ok ? lay.n_structures + " structures" : "";
  $("map-body").hidden = !open;
  const msg = !open ? null
    : task.phase === "preparing" ? note("Preparing the fingerprints…")
    : task.phase === "laying" ? note("Laying out the map…")
    : task.phase === "error" ? fault(task.error)
    : task.phase === "ready" && !ok ? note(esc(lay.message))
    : null;
  setMsg($("map-msg"), msg);
  $("map-canvas").hidden = !ok;
  $("map-legend").hidden = $("map-axes").hidden = $("map-fit").hidden = !ok;
  if (!ok){ $("map-canvas").dataset.state = task.phase; return; }
  setHTML($("map-axes"), esc(S.axisText(lay)));
  setHTML($("map-fit"), esc(S.fitText(lay)));
  setHTML($("map-legend"), legendHTML(colourError ? {kind: "none", reason: colourError, markers: [], items: []}
    : choice === "none" ? {kind: "none", reason: "Layout only: the dataset has no target.", markers: [], items: []}
    : colour ? S.legend(colour) : {kind: "none", reason: "Colouring…", markers: [], items: []}));
  draw(st);
}

function legendHTML(l){
  if (l.kind === "none") return l.reason ? "<p class='snote'>" + esc(l.reason) + "</p>" : "";
  const head = "<div class='lg-t'>" + esc(l.title) + "</div>" +
    (l.model ? "<div class='snote'>Model: " + esc(l.model) + "</div>" : "");
  const body = l.kind === "classes"
    ? "<ul class='lg-c'>" + l.items.map(it => "<li><i style='background:" + attr(it.colour) + "'></i>" + esc(it.label) + "</li>").join("") + "</ul>"
    : l.min === null ? "<p class='snote'>No point has an exact value to colour by.</p>"
    : "<div class='lg-ramp' style='background:linear-gradient(90deg," + l.stops.map(attr).join(",") + ")' role='img' aria-label='" +
        attr("Scale from " + S.number(l.min) + " to " + S.number(l.max) + (l.units ? " " + l.units : "")) + "'></div>" +
      "<div class='lg-r'><span>" + esc(S.number(l.min)) + "</span>" + (l.diverging ? "<span>0</span>" : "") + "<span>" + esc(S.number(l.max)) +
        (l.units ? " " + esc(l.units) : "") + "</span></div>";
  const marks = l.markers.length ? "<ul class='lg-m'>" + l.markers.map(m =>
    "<li><i class='mk " + m.shape + "'></i>" + esc(m.text) + " · " + m.n + "</li>").join("") + "</ul>" : "";
  return head + body + marks + (l.caveat ? "<p class='snote'>" + esc(l.caveat) + "</p>" : "");
}

/* ---------------- canvas ---------------- */
function draw(st){
  const cv = $("map-canvas"), lay = task.layout;
  const w = Math.floor(cv.parentElement.clientWidth);
  if (w < 40) return;
  const h = Math.round(Math.min(560, Math.max(240, w * 0.66)));
  const sel = st.mol.sel && task.rowOf ? task.rowOf.get(st.mol.sel.row_id) : undefined;
  const theme = document.documentElement.getAttribute("data-theme") || "";
  const sig = [lay.key, w, h, colourKey, colour && colour.key, matched ? matched.size : "all", sel, focus, hover.join(","), theme].join("|");
  cv.dataset.state = "ready"; cv.dataset.points = lay.x.length;
  cv.dataset.matched = matched ? matched.size : "all";
  cv.dataset.colour = colour ? colour.key : "";
  cv.dataset.selectedRow = st.mol.sel ? st.mol.sel.row_id : "";
  if (sig === drawn) return;
  drawn = sig;
  const dpr = window.devicePixelRatio || 1;
  cv.style.height = h + "px";
  cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
  const ctx = cv.getContext("2d");
  if (!ctx) return;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const geom = S.project(lay, w, h, PAD);
  task.geom = geom;
  const css = getComputedStyle(document.documentElement);
  const ink = css.getPropertyValue("--ink").trim() || "#111", line = css.getPropertyValue("--line-2").trim() || "#999",
        accent = css.getPropertyValue("--accent").trim() || "#c80";
  const n = lay.x.length, dim = i => matched && !matched.has(i);
  for (const pass of [0, 1]){                        /* the dimmed points first, so a kept one is never hidden */
    for (let i = 0; i < n; i++){
      if (!!dim(i) !== (pass === 0) || i === sel) continue;
      mark(ctx, geom.px[i], geom.py[i], S.pointStyle(colour, i), dim(i) ? 0.16 : 1, ink, line);
    }
  }
  if (sel !== undefined){
    const x = geom.px[sel], y = geom.py[sel];
    mark(ctx, x, y, S.pointStyle(colour, sel), 1, ink, line);
    ctx.lineWidth = 2; ctx.strokeStyle = accent; ctx.beginPath(); ctx.arc(x, y, R + 4, 0, 6.2832); ctx.stroke();
  }
  if (focus >= 0 && focus < n){
    const x = geom.px[focus], y = geom.py[focus];
    ctx.lineWidth = 1.5; ctx.strokeStyle = ink; ctx.setLineDash([3, 3]);
    ctx.beginPath(); ctx.arc(x, y, R + 7, 0, 6.2832); ctx.stroke(); ctx.setLineDash([]);
    cv.dataset.focusXy = Math.round(x) + "," + Math.round(y);
  }
}

function mark(ctx, x, y, style, alpha, ink, line){
  ctx.globalAlpha = alpha;
  ctx.beginPath();
  if (style.shape === "diamond"){
    const r = R + 1;
    ctx.moveTo(x, y - r); ctx.lineTo(x + r, y); ctx.lineTo(x, y + r); ctx.lineTo(x - r, y); ctx.closePath();
  }else if (style.shape === "square"){
    ctx.rect(x - R + 0.5, y - R + 0.5, 2 * R - 1, 2 * R - 1);
  }else ctx.arc(x, y, R, 0, 6.2832);
  if (style.fill){ ctx.fillStyle = style.fill; ctx.fill(); ctx.lineWidth = 1; ctx.strokeStyle = line; ctx.stroke(); }
  else{ ctx.lineWidth = 1.6; ctx.strokeStyle = ink; ctx.stroke(); }     /* a bound: an outline, no fill */
  ctx.globalAlpha = 1;
}

/* ---------------- hover, click, keyboard ---------------- */
function pointer(ev){
  if (!task.geom) return null;
  const r = $("map-canvas").getBoundingClientRect();
  return {x: ev.clientX - r.left, y: ev.clientY - r.top};
}

function showTip(pos){
  const el = $("map-tip");
  if (!hover.length || !task.layout){ el.hidden = true; return; }
  const lay = task.layout, idx = hover.slice(0, 6), snapshot = hover.join(",");
  el.hidden = false;
  const build = got => {
    if (hover.join(",") !== snapshot) return;
    el.innerHTML = idx.map((i, k) => {
      const row = got[k];
      const extra = lay.row_ids[i].length > 1 ? " · " + lay.row_ids[i].length + " rows: ids " + lay.row_ids[i].join(", ") : " · row id " + lay.row_id[i];
      const what = S.pointText(colour, i);
      return "<div class='tp" + (k ? " more" : "") + "'>" +
        (k === 0 && row && row.svg ? "<span class='mdepict'>" + safeSvg(row.svg) + "</span>" : "") +
        "<b>" + esc(row ? row.label : "row " + lay.row_id[i]) + "</b>" +
        "<span class='mono'>" + esc(what ? what + extra : extra.slice(3)) + "</span></div>";
    }).join("") + (hover.length > idx.length ? "<div class='tp more'>+ " + (hover.length - idx.length) + " more at this position</div>" : "") +
      (hover.length > 1 ? "<div class='tp more'>" + hover.length + " structures overlap here</div>" : "");
  };
  build(idx.map(() => null));
  Promise.all(idx.map(i => getRow(lay.row_id[i]))).then(build);
  if (pos){
    const w = el.parentElement.clientWidth;
    el.style.left = Math.max(4, Math.min(w - 210, pos.x + 14)) + "px";
    el.style.top = Math.max(4, pos.y + 14) + "px";
  }
}

function setHover(list, pos){
  if (list.join(",") === hover.join(",")){ if (list.length) showTip(pos); return; }
  hover = list;
  drawn = "";
  showTip(pos);
  commit();
}

function say(i){
  const lay = task.layout, what = S.pointText(colour, i);
  $("map-live").textContent = "Point " + (i + 1) + " of " + lay.x.length + ", row id " + lay.row_id[i] +
    (what ? ", " + what : "") + (lay.row_ids[i].length > 1 ? ", " + lay.row_ids[i].length + " rows share this structure" : "");
}

export function bind(){
  $("map-tog").onclick = () => {
    open = !open; drawn = "";
    if (open && task.phase === "error") task = idle(task.id);     /* opening again tries again */
    commit();
  };
  $("map-colour").onchange = ev => { choice = ev.target.value; commit(); };
  const cv = $("map-canvas");
  cv.onpointermove = ev => {
    const p = pointer(ev);
    if (p) setHover(S.hits(task.geom.px, task.geom.py, p.x, p.y, HIT), p);
  };
  cv.onpointerleave = () => setHover([], null);
  cv.onclick = ev => {
    const p = pointer(ev);
    if (!p) return;
    const found = S.hits(task.geom.px, task.geom.py, p.x, p.y, HIT);
    if (found.length){ focus = found[0]; select(found[0]); }
  };
  cv.onkeydown = ev => {
    if (!task.layout || !task.layout.x) return;
    const n = task.layout.x.length;
    const move = {ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1}[ev.key];
    if (move){
      ev.preventDefault();
      focus = S.stepIndex(focus, move, n);
    }else if (ev.key === "Home"){ ev.preventDefault(); focus = 0; }
    else if (ev.key === "End"){ ev.preventDefault(); focus = n - 1; }
    else if ((ev.key === "Enter" || ev.key === " ") && focus >= 0){ ev.preventDefault(); return select(focus); }
    else return;
    hover = [focus]; drawn = "";
    showTip(task.geom ? {x: task.geom.px[focus], y: task.geom.py[focus]} : null);
    say(focus);
    commit();
  };
  cv.onblur = () => { focus = -1; hover = []; drawn = ""; $("map-tip").hidden = true; commit(); };
  if (window.ResizeObserver) new ResizeObserver(() => { if (open && task.phase === "ready"){ drawn = ""; commit(); } }).observe($("map-body"));
  if (window.MutationObserver)
    new MutationObserver(() => { drawn = ""; commit(); }).observe(document.documentElement, {attributes: true, attributeFilter: ["data-theme"]});
}
