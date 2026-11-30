/* The chemical-space map's logic, apart from the page: what the colours are, how a point
   is placed and found, what the legend and captions say, and which colourings a dataset
   offers. Pure, so it is tested without a browser (tests/js/space.test.js). */

/* ---- colour: a palette that survives colour-blindness ---- */

/* Continuous (viridis, five stops): monotone in lightness, safe for the common
   colour-vision deficiencies. A residual uses a blue-white-orange diverging scale, also safe. */
export const SEQUENTIAL = ["#440154", "#3b528b", "#21908d", "#5dc863", "#fde725"];
export const DIVERGING = ["#2166ac", "#92c5de", "#f7f7f7", "#f4a582", "#b35806"];
/* Categorical: Okabe-Ito, which is distinguishable under every common deficiency. */
export const CATEGORICAL = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#F0E442"];
export const GREY = "#8c9a9e";

const rgb = hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16));
const hex2 = n => ("0" + Math.round(Math.max(0, Math.min(255, n))).toString(16)).slice(-2);

/* The colour of value v on {min, max, diverging}: a position along the scale's stops. */
export function colourAt(scale, v){
  const stops = (scale.diverging ? DIVERGING : SEQUENTIAL).map(rgb);
  const span = scale.max - scale.min;
  const t = span > 0 ? Math.max(0, Math.min(1, (v - scale.min) / span)) : 0.5;
  const pos = t * (stops.length - 1), i = Math.min(stops.length - 2, Math.floor(pos)), f = pos - i;
  return "#" + [0, 1, 2].map(k => hex2(stops[i][k] + (stops[i + 1][k] - stops[i][k]) * f)).join("");
}

export const categoryColour = i => CATEGORICAL[((i % CATEGORICAL.length) + CATEGORICAL.length) % CATEGORICAL.length];

/* How point i is drawn: {fill, shape}. A bound is a hollow diamond, never a colour (it takes no
   part in the scale); a missing or not-comparable value is grey. */
export function pointStyle(colour, i){
  if (!colour || !colour.available) return {fill: GREY, shape: "circle", plain: true};
  const s = colour.state[i], v = colour.value[i];
  if (s === "c") return {fill: null, shape: "diamond"};
  if (s === "m") return {fill: GREY, shape: "circle"};
  if (s === "x") return {fill: GREY, shape: "square"};
  if (colour.kind === "classification") return {fill: categoryColour(v), shape: "circle"};
  return {fill: colourAt(colour.scale, v), shape: "circle"};
}

/* ---- geometry ---- */

/* Pixel positions for a layout in a w x h box: one scale for both axes (distances stay
   distances), centred, with a margin. */
export function project(layout, w, h, pad){
  const n = layout.x.length, px = new Float32Array(n), py = new Float32Array(n);
  if (!n) return {px, py};
  const lo = a => a.reduce((m, v) => Math.min(m, v), Infinity), hi = a => a.reduce((m, v) => Math.max(m, v), -Infinity);
  const x0 = lo(layout.x), x1 = hi(layout.x), y0 = lo(layout.y), y1 = hi(layout.y);
  const dx = x1 - x0 || 1, dy = y1 - y0 || 1;
  const k = Math.min((w - 2 * pad) / dx, (h - 2 * pad) / dy);
  const ox = (w - dx * k) / 2, oy = (h - dy * k) / 2;
  for (let i = 0; i < n; i++){
    px[i] = ox + (layout.x[i] - x0) * k;
    py[i] = h - (oy + (layout.y[i] - y0) * k);      /* y grows upward, as on a plot */
  }
  return {px, py};
}

/* Every point within r pixels of (mx, my), nearest first. Points that overlap (a duplicate
   position) are all returned, so a hover lists them all. */
export function hits(px, py, mx, my, r){
  const out = [], r2 = r * r;
  for (let i = 0; i < px.length; i++){
    const dx = px[i] - mx, dy = py[i] - my, d = dx * dx + dy * dy;
    if (d <= r2) out.push({i, d});
  }
  out.sort((a, b) => a.d - b.d || a.i - b.i);
  return out.map(h => h.i);
}

/* The point after / before i in order, wrapping: how the keyboard walks the map. */
export const stepIndex = (i, delta, n) => n ? (((i < 0 ? (delta > 0 ? -1 : 0) : i) + delta) % n + n) % n : -1;

/* point index of each row id (every row of a structure reaches its point) */
export function rowIndex(layout){
  const m = new Map();
  layout.row_ids.forEach((rids, i) => rids.forEach(r => m.set(r, i)));
  return m;
}

/* ---- what the page says ---- */

export const pct = v => (Math.round(v * 1000) / 10) + "%";

export function axisText(layout){
  const ve = layout.variance_explained || [];
  return "Embedding: " + (layout.method || "PCA") + " of ECFP4 bit vectors. Axis 1 (horizontal) explains " +
    pct(ve[0] || 0) + " of the variance, axis 2 (vertical) " + pct(ve[1] || 0) +
    ". Distances are only comparable within this map.";
}

export function fitText(layout){
  const n = layout.n_structures;
  const skipped = layout.n_skipped_rows
    ? " " + layout.n_skipped_rows + " row" + (layout.n_skipped_rows === 1 ? "" : "s") + " with no valid structure " +
      (layout.n_skipped_rows === 1 ? "is" : "are") + " not on the map."
    : "";
  if (!layout.sampled)
    return n + " distinct structures, all used to fit the axes." + skipped;
  return layout.n_fitted + " of " + n + " distinct structures were used to fit the axes (a seeded sample, seed " +
    layout.seed + "); the other " + layout.n_projected + " are projected onto them." + skipped;
}

/* What the legend shows for a colouring: {title, kind, ramp?, items?, markers, caveat, model}. */
export function legend(colour){
  if (!colour) return null;
  if (!colour.available) return {title: "", kind: "none", reason: colour.reason || "", markers: [], items: []};
  const n = colour.n_points || {};
  const markers = [];
  if (n.censored) markers.push({shape: "diamond", text: "bound (censored), not on the scale", n: n.censored});
  if (n.missing) markers.push({shape: "circle-grey", text: "no value", n: n.missing});
  if (n.unavailable) markers.push({shape: "square-grey", text: "not comparable", n: n.unavailable});
  const base = {title: colour.label, markers, caveat: colour.caveat || "",
                model: colour.model ? colour.model.name : ""};
  if (colour.kind === "classification")
    return {...base, kind: "classes", items: colour.classes.map((c, i) => ({label: c, colour: categoryColour(i)}))};
  return {...base, kind: "ramp", items: [], units: colour.units || "",
          min: colour.scale ? colour.scale.min : null, max: colour.scale ? colour.scale.max : null,
          diverging: !!(colour.scale && colour.scale.diverging),
          stops: (colour.scale && colour.scale.diverging ? DIVERGING : SEQUENTIAL)};
}

export const number = v => v === null || v === undefined ? "—" : String(Math.round(v * 1000) / 1000);

/* The sentence a point's colour makes, for a tooltip or the live region. */
export function pointText(colour, i){
  if (!colour || !colour.available) return "";
  const s = colour.state[i], v = colour.value[i];
  if (s === "v")
    return colour.kind === "classification" ? colour.classes[v] : number(v) + (colour.units ? " " + colour.units : "");
  return (colour.notes && colour.notes[String(i)]) || (s === "c" ? "bound" : "no value");
}

/* The colourings a dataset offers, from its target and the kept prediction sets (ds.predictions):
   {value, label, mode, set}. A residual is offered for a regression model; the server says when
   it is not comparable. With no target there is the layout alone. */
export function colourOptions(ds){
  if (!ds || !ds.target) return [{value: "none", label: "Layout only (no target)", mode: "none", set: ""}];
  const out = [{value: "target", label: "Target: " + ds.target.column, mode: "target", set: ""}];
  const regression = ds.target.kind === "regression";
  for (const p of ds.predictions || []){
    const name = (p.experiment && p.experiment.name) || "model";
    const sets = p.key, tag = p.experiment && p.experiment.deleted ? " (model deleted)" : "";
    out.push({value: "prediction:" + sets, label: "Prediction: " + name + tag, mode: "prediction", set: sets});
    if (regression && (p.outputs || []).some(o => o.name === "value"))
      out.push({value: "residual:" + sets, label: "Residual: " + name + tag, mode: "residual", set: sets});
  }
  return out;
}

export const keepOption = (options, value) => options.some(o => o.value === value) ? value : (options[0] || {}).value;

/* A colouring's identity on the page: nothing is shown under a legend it was not made with. */
export const colourRequestKey = (layoutKey, option) => layoutKey + "|" + option.mode + "|" + option.set;

/* The filters of the grid, as a stable text: the map asks again when it changes. */
export const filterKey = query => JSON.stringify((query && query.filters) || []);

/* ---- the job that prepares fingerprints, as the page follows it ---- */
export const POLL_MS = 600;
export const isTerminal = s => s === "done" || s === "error" || s === "cancelled";
export function prepareFailure(job){
  return job.state === "error" ? (job.error || "preparing the fingerprints failed")
    : job.state === "cancelled" ? "preparing the fingerprints was cancelled" : "";
}
