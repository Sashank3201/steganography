/**
 * Does the work right here, in the browser, and sends nothing anywhere.
 *
 * It takes the place of web/api.js, which asks the server. The page cannot tell the difference, so
 * both have to offer the same six functions.
 */

/** Something the user should read. */
export class Problem extends Error {}

/** Give everybody a copy with a mark of their own. */
export async function markCopies(picture, names, { remember = false } = {}) {
  const { original, key, copies } = await run("mark", await bytesOf(picture), names);
  const id = crypto.randomUUID();
  const campaign = { original, key, names };
  run("warm_up", original); // Tracing will be faster if this happens while the visitor still reads.
  campaigns.set(id, campaign);
  if (remember) await write(id, campaign);
  return {
    id,
    original: png(original),
    copies: copies.map((copy, index) => ({ name: names[index], load: async () => png(copy) })),
    loadAll: async () => new Blob([await run("pack", names, copies)], { type: "application/zip" }),
  };
}

/** Find out from whose copy a leak was made. */
export async function traceLeak(id, leak) {
  const campaign = campaigns.get(id) ?? (await read(id));
  if (!campaign) throw new Problem("This browser does not remember these copies anymore.");
  const { original, key, names } = campaign;
  return run("trace", original, key, names, await bytesOf(leak));
}

/** Return the original and the copies of some people again. */
export async function picturesOf(id, wanted) {
  const { original, key, names } = campaigns.get(id) ?? (await read(id));
  const copies = await run("copies", original, key, wanted.map((name) => names.indexOf(name)));
  return { original: png(original), copies: copies.map(png) };
}

/** Return the picture with a message in it, and the same picture without it. */
export async function hideMessage(picture, message, password) {
  const { before, after } = await run("hide", await bytesOf(picture), message, password);
  return { before: png(before), picture: png(after) };
}

/** Return the message as a text, or as a file if it is not one. */
export async function readMessage(picture, password) {
  const message = await run("read", await bytesOf(picture), password);
  return typeof message === "string" ? message : new Blob([message]);
}

/** Say how suspicious a picture is. */
export const checkPicture = async (picture) => run("check", await bytesOf(picture));

const png = (bytes) => new Blob([bytes], { type: "image/png" });
const bytesOf = async (blob) => new Uint8Array(await blob.arrayBuffer());

// The program runs in the background. It starts to load at once, unless the visitor saves data.

const waiting = new Map();
let worker = null;
let last = 0;
if (!navigator.connection?.saveData) start();

function start() {
  worker = new Worker("worker.js", { type: "module" });
  worker.addEventListener("message", ({ data }) => (data.state ? show(data) : answer(data)));
  worker.addEventListener("error", () => show({ state: "failed" }));
}

function run(task, ...values) {
  if (!worker) start();
  return new Promise((resolve, reject) => {
    waiting.set(++last, { resolve, reject });
    worker.postMessage({ id: last, task, values });
  });
}

function answer({ id, result, problem, error }) {
  const { resolve, reject } = waiting.get(id);
  waiting.delete(id);
  if (problem) reject(new Problem(problem));
  else if (error) reject(new Error(error));
  else resolve(result);
}

/** Tell the page how far the program is. */
function show({ state, done, total, error }) {
  // Whoever has been here before has everything already, so there is nothing to wait for.
  if (state === "loading" && navigator.serviceWorker?.controller) state = "starting";
  dispatchEvent(new CustomEvent("program", { detail: { state, done, total } }));
  if (error) console.error(error);
  if (state === "ready") keep().catch(() => {}); // Some browsers cannot, and it works anyway.
}

/** Keep everything for the next time. After that, the page no longer needs the internet. */
async function keep() {
  if (!navigator.serviceWorker || navigator.connection?.saveData) return;
  await navigator.serviceWorker.register("offline.js");
  await navigator.serviceWorker.ready;
  dispatchEvent(new CustomEvent("program", { detail: { state: "kept" } }));
}

// What tracing needs: the original and the key. This browser keeps it, and nobody else ever sees it.

const campaigns = new Map();

const read = (id) => storage("readonly", (store) => store.get(id)).catch(() => null);

/** Remember only the last one, because pictures are large. Without a storage, forget it on reload. */
const write = (id, campaign) =>
  storage("readwrite", (store) => {
    store.clear();
    return store.put(campaign, id);
  }).catch(() => null);

async function storage(mode, action) {
  const opening = indexedDB.open("copies", 1);
  opening.onupgradeneeded = () => opening.result.createObjectStore("copies");
  const database = await finished(opening);
  try {
    return await finished(action(database.transaction("copies", mode).objectStore("copies")));
  } finally {
    database.close();
  }
}

const finished = (request) =>
  new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
