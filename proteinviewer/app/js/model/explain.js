/* One molecule's model attributions as the page words them: the request, which class is
   shown, the accounting of the margin, the legend and the framing. Pure -- no DOM, no fetch --
   so it is testable without a browser (`npm test`).

   The server's side is POST /api/dataset/explain {dataset_id, row_id, experiment_id}
   (ligandbench/explain.py): atoms, fragments, descriptor terms, the absent-bit bucket and the
   base, all in the model's raw margin, plus an SVG per class coloured on the molecule's own
   atom ids. Nothing is recomputed here: a number shown is a number the server sent, and the
   rows of the accounting are those it checked to sum to the margin. */

export const DISCLAIMER = "These are model attributions, not a mechanism or an SAR claim.";
export const ALLOCATION_NOTE =
  "Fingerprint bits are shared among atoms by a visualisation convention (a bit's value is split " +
  "equally among its environments, then among their atoms); where a bit has several environments " +
  "or hash-colliding ones it is not a unique chemical explanation.";

/* A signed number with a fixed number of significant digits: the sign is always shown, so a
   contribution reads as a push up or down. */
export function signed(v, digits = 3){
  if (typeof v !== "number" || !isFinite(v)) return "—";
  /* A small but real value is shown in exponent form rather than as +0.000. */
  if (v !== 0 && Math.abs(v) < 0.5 * Math.pow(10, -digits)) return (v > 0 ? "+" : "−") + Math.abs(v).toExponential(1);
  const t = v;
  return (t > 0 ? "+" : t < 0 ? "−" : "") + Math.abs(t).toFixed(digits);
}
export const plain = (v, digits = 3) => typeof v === "number" && isFinite(v) ? v.toFixed(digits) : "—";

export function canExplain(ds, row, choice, option){
  if (!ds || !row) return {ok: false, reason: ""};
  if (!row.smiles) return {ok: false, reason: "This row has no structure to explain."};
  if (!choice) return {ok: false, reason: "Choose a model in the panel above."};
  if (option && option.disabled) return {ok: false, reason: "This model cannot be used: " + option.reason + "."};
  return {ok: true, reason: ""};
}

export const requestBody = (ds, row, choice) => ({dataset_id: ds.dataset_id, row_id: row.row_id, experiment_id: choice});

/* The same answer is not shown for another row, model or dataset. */
export const sameTarget = (a, b) => !!a && !!b && a.dataset === b.dataset && a.row === b.row && a.experiment === b.experiment;

/* The class shown: the one asked for if the model has it, else the predicted one (the most
   probable) for a multiclass model, else the only block. */
export function classOptions(ex){
  return (ex.classes || []).map(c => ({label: c.class, text: c.class === null ? "" : String(c.class)}));
}
export function pickClass(ex, wanted){
  const blocks = ex.classes || [];
  if (!blocks.length) return null;
  const hit = blocks.find(c => String(c.class) === String(wanted));
  if (hit) return hit;
  if (ex.kind === "multiclass"){
    const p = (ex.prediction && ex.prediction.probabilities) || {};
    const best = Object.keys(p).sort((a, b) => p[b] - p[a])[0];
    return blocks.find(c => c.class === best) || blocks[0];
  }
  return blocks[0];
}

const percent = p => (100 * p).toFixed(1) + "%";

/* How the scale is named: what a number on the map means. */
export function scaleText(ex){
  if (ex.kind === "regression") return "Contributions are in the model's output units" + (ex.units ? " (" + ex.units + ")" : "") + ", added to the base value.";
  if (ex.kind === "binary") return "Contributions are in log odds of " + ex.positive_class + " (the margin), not in probability; the probability is shown separately.";
  return "Contributions are in class scores (margins) for the class shown, not probabilities; the probabilities come from softmax over all class scores and are shown separately.";
}

export function predictionText(ex, cls){
  const p = ex.prediction;
  if (ex.kind === "regression") return "Prediction " + plain(p, 3) + (ex.units ? " " + ex.units : "");
  if (ex.kind === "binary") return "Predicted probability of " + p.class + ": " + percent(p.probability);
  const probs = Object.keys(p.probabilities).sort((a, b) => p.probabilities[b] - p.probabilities[a])
    .map(k => k + " " + percent(p.probabilities[k]));
  return "Predicted probabilities: " + probs.join(", ") + (cls && cls.class !== null ? " · explaining class " + cls.class : "");
}

export function marginText(ex, cls){
  const unit = ex.kind === "regression" ? (ex.units ? " " + ex.units : "") : ex.kind === "binary" ? " log odds" : " (class score)";
  return plain(cls.raw_margin, 3) + unit;
}

/* The unit a contribution is in, as the table header and the legend name it. */
export const unitOf = ex => ex.kind === "regression" ? (ex.units || "") : ex.kind === "binary" ? "log odds" : "class score";

/* The rows that add up to the margin, in the order they are added. Each term carries `bar`: its
   share of the largest term, signed, for a small bar in the table; the base is where the sum
   starts, not a push, so it has none. */
export function accounting(ex, cls){
  const rows = [
    {key: "base", label: "Base value", value: cls.base},
    {key: "atoms", label: "Atom terms (fingerprint bits on atoms)", value: cls.atom_total},
    {key: "descriptors", label: "Whole-molecule descriptors", value: cls.descriptor_total},
    {key: "absent", label: "Absent / unmapped fingerprint terms", value: cls.absent.total},
  ];
  const sum = rows.reduce((s, r) => s + r.value, 0);
  const top = Math.max(0, ...rows.filter(r => r.key !== "base").map(r => Math.abs(r.value)));
  return {rows: rows.map(r => Object.assign({text: r.key === "base" ? plain(r.value) : signed(r.value),
            bar: r.key === "base" || !top ? null : r.value / top}, r)),
          total: sum, totalText: plain(sum), margin: cls.raw_margin, tolerance: cls.tolerance !== undefined ? cls.tolerance : ex.tolerance, unit: unitOf(ex)};
}

export const fragmentRows = cls => (cls.fragments || []).map(f => ({
  id: f.id, kind: f.kind, smiles: f.smiles, atoms: f.atoms.join(", "), text: signed(f.total), value: f.total}));

export const descriptorRows = cls => (cls.descriptors || []).map(d => ({
  name: d.name, valueText: plain(d.value, 2), text: signed(d.contribution), value: d.contribution}));

/* Atoms in order, strongest first, for a reader who cannot see the colours. */
export const atomRows = (cls, limit = 8) => (cls.atoms || []).slice()
  .sort((a, b) => Math.abs(b.contribution) - Math.abs(a.contribution)).slice(0, limit)
  .map(a => ({atom: a.atom, text: signed(a.contribution), value: a.contribution}));

/* Bits whose allocation is not unique: counted, so the caveat is as large as the problem. */
export function allocationFlags(cls){
  let repeated = 0, collision = 0;
  for (const b of cls.bits || []){
    if (b.flags.includes("collision")) collision++;
    else if (b.flags.includes("repeated")) repeated++;
  }
  return {repeated, collision, absentBits: (cls.absent.terms || []).length};
}

/* The legend of the atom map: a gradient from the scale's own stops, zero in the middle. */
export function legend(ex, cls){
  const s = cls.atom_scale, c = s.colors;
  const unit = unitOf(ex);
  return {
    gradient: "linear-gradient(to right," + c.negative + "," + c.zero + "," + c.positive + ")",
    min: signed(-s.max_abs), mid: "0", max: signed(s.max_abs), unit,
    negative: "lowers the prediction (blue)", positive: "raises the prediction (orange)",
  };
}

/* The scaffold line: never an applicability claim. */
export function scaffoldText(ex){
  const s = ex.scaffold || {};
  const parts = [];
  if (s.in_training === false) parts.push("Scaffold not represented in training.");
  else if (s.in_training === true) parts.push("This scaffold occurs in the training data.");
  else if (s.message) parts.push(s.message + ".");
  if (s.note) parts.push(s.note);
  return parts.join(" ");
}

export function errorText(err){
  const m = String((err && err.message) || err || "unknown error"), s = err && err.status;
  if (err && err.stale) return "This server predates explanations — restart it.";
  if (s === 404) return "The model or the dataset is not there any more (" + m + ").";
  if (s === 409) return "This cannot be explained now: " + m;
  if (s === 400) return "The server refused this request: " + m;
  if (s === 503) return "This server cannot explain predictions: " + m;
  return "Could not explain this prediction: " + m;
}

/* ---------------- stepping through the page, and remembering ---------------- */

/* Where a row is among the rows of the page, and the rows either side of it. */
export function position(rows, rowId){
  const list = rows || [], i = list.findIndex(r => r.row_id === rowId);
  if (i < 0) return {i: -1, n: list.length, prev: null, next: null};
  return {i, n: list.length, prev: i > 0 ? list[i - 1] : null, next: i < list.length - 1 ? list[i + 1] : null};
}

/* One explanation is for one dataset, row and model; the page keeps the last few so that
   stepping back to a ligand shows what was asked already. */
export const cacheKey = t => t.dataset + "|" + t.row + "|" + t.experiment;

export function remember(cache, key, value, limit = 40){
  cache.delete(key);
  cache.set(key, value);
  while (cache.size > limit) cache.delete(cache.keys().next().value);
  return cache;
}

/* ---------------- keys ---------------- */

/* What a key press means for stepping through ligands and the explanation: "prev", "next", "close", "explain", or
   null. Not while typing in a field, nor with a modifier (those are the browser's). `e` is
   {key, ctrlKey, metaKey, altKey, shiftKey, tag, editable}. */
export function navKey(e){
  if (e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || e.editable) return null;
  if (/^(INPUT|SELECT|TEXTAREA)$/.test(e.tag || "")) return null;
  switch (e.key){
    case "ArrowLeft": return "prev";
    case "ArrowRight": return "next";
    case "Escape": return "close";
    case "e": case "E": return "explain";
    default: return null;
  }
}
