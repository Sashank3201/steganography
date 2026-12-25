/** Runs the Python engine in the background, so that the page never freezes. */

const FOLDER = "python"; // Both are filled in by build.py.
const TOTAL = 0;

const python = start();
python.catch((error) => postMessage({ state: "failed", error: String(error) }));

async function start() {
  countDownloads();
  const { loadPyodide } = await import(`./${FOLDER}/pyodide.mjs`);
  const { packages } = await (await fetch(`${FOLDER}/packages.json`)).json();
  const pyodide = await loadPyodide({ packages });
  const ours = await (await fetch(`${FOLDER}/engine.zip`)).arrayBuffer();
  postMessage({ state: "starting" });
  pyodide.unpackArchive(ours, "zip");
  const { run } = pyodide.pyimport("standalone.in_browser");
  postMessage({ state: "ready" });
  return { pyodide, run };
}

/** Tell the page how much of the program has arrived. */
function countDownloads() {
  const original = globalThis.fetch;
  let done = 0;
  globalThis.fetch = async (...request) => {
    const response = await original(...request);
    if (!response.body) return response;
    const counter = new TransformStream({
      transform(chunk, controller) {
        done += chunk.length;
        postMessage({ state: "loading", done, total: TOTAL });
        controller.enqueue(chunk);
      },
    });
    return new Response(response.body.pipeThrough(counter), response);
  };
}

onmessage = async ({ data: { id, task, values } }) => {
  try {
    const { pyodide, run } = await python;
    const answer = run(task, ...values.map((value) => pyodide.toPy(value)));
    const { result, problem } = answer.toJs({ dict_converter: Object.fromEntries });
    answer.destroy();
    postMessage({ id, result, problem });
  } catch (error) {
    postMessage({ id, error: String(error) });
  }
};
