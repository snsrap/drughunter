/* The server's API: every request the page makes to serve.py goes through
   here, so errors come back as one kind of Error with a readable message. */

/* The response shape this page expects; see proteinviewer/service.py. */
export const API_VERSION = 7;

export class StaleServerError extends Error {}

/* A serve.py older than an endpoint answers it with an HTML error page, so
   check the content type before parsing -- otherwise the failure surfaces as
   an unhelpful JSON syntax error about "<!DOCTYPE". */
function isJSON(r){
  return (r.headers.get("content-type") || "").indexOf("json") !== -1;
}

async function request(url, init){
  const r = await fetch(url, init);
  if (!isJSON(r)){
    if (r.status === 501 || r.status === 404)
      throw new StaleServerError("this serve.py predates this page — restart it");
    throw new Error("server returned HTTP " + r.status + ", not JSON");
  }
  const j = await r.json();
  if (!r.ok){
    const err = new Error(j.error || ("HTTP " + r.status));
    err.status = r.status;     /* a caller can tell a vanished run (404) from a refusal */
    if (j.report) err.report = j.report;   /* a delete that did not finish says which parts did */
    throw err;
  }
  return j;
}

function post(url, body){
  return request(url, {method: "POST", headers: {"Content-Type": "application/json"},
                       body: JSON.stringify(body)});
}

/* Which tools the server found. Rejects with StaleServerError if the server
   is older than this page. */
export async function status(){
  const j = await request("/api/status");
  if (j.api !== API_VERSION) throw new StaleServerError("this serve.py predates this page — restart it");
  return j;
}
/* Post a structure once; later runs name it by the returned token. */
export function bufferStructure(st){
  return post("/api/structure", {id: st.token, fmt: st.fmt, data: st.data});
}
export function findPockets(body){ return post("/api/pockets", body); }
/* Move one buffered structure onto another: {token, reference, on, mobileOn}
   -> {data, fit}. */
export function superpose(body){ return post("/api/superpose", body); }
/* The session's output directory: started on demand, then named by every
   request that produces a file. */
export function createProject(name){ return post("/api/project", {name}); }
export function projectStatus(id){
  return request("/api/project?id=" + encodeURIComponent(id));
}
export function saveProject(body){ return post("/api/project/save", body); }
export function prepare(body){ return post("/api/prep", body); }
export function startGeneration(body){ return post("/api/generate", body); }
/* Score a finished job's poses in their pockets: {job, token, mode, padding,
   ranks, project} -> {job, ranks, mode}. Its own run, polled with scoreJob. */
export function startScoring(body){ return post("/api/score-poses", body); }
export function scoreJob(id){
  return request("/api/score-job?id=" + encodeURIComponent(id));
}
/* opts.molecules / opts.table also fetch the SDF per pocket and the rows. */
export function job(id, opts){
  opts = opts || {};
  return request("/api/job?id=" + encodeURIComponent(id) +
                 (opts.molecules ? "&mols=1" : "") + (opts.table ? "&table=1" : ""));
}

/* Ligand datasets. An upload is staged until its columns are chosen:
   upload -> {dataset_id, state: "staged", columns, n_rows, structure_candidates}, then
   resolve with the choices -> the dataset, ready. Cancel removes a staged one.
   Rows come a page at a time, sorted and filtered by the server. */
export function datasetUpload(name, data){ return post("/api/dataset/upload", {name, data}); }
export function datasetResolve(body){ return post("/api/dataset/resolve", body); }
export function datasetCancel(id){ return post("/api/dataset/cancel", {dataset_id: id}); }
export function dataset(id){ return request("/api/dataset?id=" + encodeURIComponent(id)); }
export function datasetRows(body){ return post("/api/dataset/rows", body); }
/* The dashboard's statistics for a ready dataset: one answer of counts, bins and
   class counts, never rows. The server computes it once and keeps it. */
export function datasetSummary(id){ return request("/api/dataset/summary?id=" + encodeURIComponent(id)); }

/* Training: POST starts a job and answers its progress dict; GET polls it; the
   completed run's record is its own request, and cancel stops a queued or running
   one. A run is known by the id the first answer gives. */
export function startTraining(body){ return post("/api/training", body); }
export function trainingProgress(id){ return request("/api/training?id=" + encodeURIComponent(id)); }
export function trainingRun(id){ return request("/api/training/run?id=" + encodeURIComponent(id)); }
export function cancelTraining(id){ return post("/api/training/cancel", {id}); }

/* The experiment registry: register a completed run by its id and a name; list
   (selectable ones, or every record with all=true); read one record in full; rename
   and edit annotations; delete for good (answers the per-part report). */
export function registerExperiment(runId, name){ return post("/api/experiments", {run_id: runId, name}); }
export function experiments(all){ return request("/api/experiments" + (all ? "?all=true" : "")); }
export function experiment(id){ return request("/api/experiments?id=" + encodeURIComponent(id)); }
export function updateExperiment(body){ return post("/api/experiments/update", body); }
export function deleteExperiment(id){ return post("/api/experiments/delete", {id}); }

/* Applying a registered model to every row of a ready dataset: POST starts a job and answers
   its progress (it names the dataset and experiment it was started for); GET polls it; cancel
   stops a queued or running one. The dataset's predictions are its columns and the sets kept
   for it; a set is removed by its key. */
export function startPrediction(body){ return post("/api/dataset/predict", body); }
export function predictionProgress(id){ return request("/api/dataset/predict?id=" + encodeURIComponent(id)); }
export function cancelPrediction(id){ return post("/api/dataset/predict/cancel", {id}); }
export function datasetPredictions(datasetId){ return request("/api/dataset/predictions?dataset_id=" + encodeURIComponent(datasetId)); }
export function deletePredictions(datasetId, key){ return post("/api/dataset/predictions/delete", {dataset_id: datasetId, key}); }

/* One row's model attributions (per atom, fragment, descriptor), computed on request for that row
   only and kept by the server. */
export function explainRow(body){ return post("/api/dataset/explain", body); }

/* Activity cliffs. The list: POST answers `state` preparing or searching (with the similarity job)
   until it is made, then done with a result; ask again to follow it. One pair's comparison is a
   job of its own: start, poll, cancel. The model overlay is read for a pair on request. */
export function cliffs(body){ return post("/api/dataset/cliffs", body); }
export function startCliffCompare(body){ return post("/api/dataset/cliffs/compare", body); }
export function cliffCompareProgress(id){ return request("/api/dataset/cliffs/compare?id=" + encodeURIComponent(id)); }
export function cancelCliffCompare(id){ return post("/api/dataset/cliffs/compare/cancel", {id}); }
export function cliffModels(datasetId, a, b){
  return request("/api/dataset/cliffs/models?dataset_id=" + encodeURIComponent(datasetId) + "&row_a=" + a + "&row_b=" + b);
}

/* The chemical-space map. Fingerprints are prepared once (a job, shared with the similarity service):
   POST prepare answers {state: "done"} when they are kept, or a job to poll. Then the layout (kept by the
   server), its colours (kept apart, one answer per mode and prediction set), and which points the
   grid's filter keeps. */
export function spaceLayout(datasetId){ return post("/api/dataset/space", {dataset_id: datasetId}); }
export function spaceColour(body){ return post("/api/dataset/space/colour", body); }
export function spaceMatch(body){ return post("/api/dataset/space/match", body); }

/* Similar molecules: the dataset's fingerprints (prepared once, as a job the server owns) and one
   row's neighbours with what was measured and predicted for them. */
export function similarityStatus(id){ return request("/api/dataset/similarity?id=" + encodeURIComponent(id)); }
export function similarityPrepare(id){ return post("/api/dataset/similarity/prepare", {dataset_id: id}); }
export function similarityJob(id){ return request("/api/dataset/similarity/job?id=" + encodeURIComponent(id)); }
export function similarityCancel(id){ return post("/api/dataset/similarity/cancel", {id}); }
export function similarityMolecule(body){ return post("/api/dataset/similarity/molecule", body); }

/* The series view: the dataset's scaffold groups with their statistics, and one series' R-group
   table (with the kept predictions joined on). Both are computed by the server and kept. */
export function datasetSeries(id, minSize){
  return request("/api/dataset/series?id=" + encodeURIComponent(id) + "&min_size=" + encodeURIComponent(minSize));
}
export function datasetSeriesRgroups(body){ return post("/api/dataset/series/rgroups", body); }
