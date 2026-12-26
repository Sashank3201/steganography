/**
 * Lets the server do the work, as a guest who is forgotten after a day.
 *
 * There is a second version of this file, which does the work itself: standalone/api.js. The page
 * cannot tell the difference, so both have to offer the same six functions.
 */

let token = localStorage.getItem("token");

/** Something the user should read. */
export class Problem extends Error {}

const recent = new Map();

/** Give everybody a copy with a mark of their own. */
export async function markCopies(picture, names) {
  const file = await upload(picture);
  const order = { name: "From the web page", file_id: file.id, recipients: names };
  const created = await post("/v1/campaigns", order);
  await resultOf(created.job_id);
  const campaign = await get(`/v1/campaigns/${created.id}`);
  const copies = campaign.recipients.map((person) => ({
    name: person.label,
    load: () => download(`/v1/files/${person.marked_file_id}/content`),
  }));
  recent.set(campaign.id, { original: picture, copies });
  return {
    id: campaign.id,
    copies,
    loadAll: () => download(`/v1/campaigns/${campaign.id}/copies`),
  };
}

/** Find out from whose copy a leak was made. */
export async function traceLeak(campaign, leak) {
  const job = await upload(leak, `/v1/campaigns/${campaign}/trace`);
  return resultOf(job.id);
}

/** Return the original and the copies of some people again, unless this was before a reload. */
export async function picturesOf(id, wanted) {
  if (!recent.has(id)) return null;
  const { original, copies } = recent.get(id);
  const theirs = copies.filter(({ name }) => wanted.includes(name));
  return { original, copies: await Promise.all(theirs.map(({ load }) => load())) };
}

/** Return the picture with a message in it, and the same picture without it. */
export async function hideMessage(picture, message, password, mode) {
  const file = await upload(picture);
  const job = await post("/v1/stego/embed", { file_id: file.id, message, password, mode });
  const result = await resultOf(job.id);
  return { before: picture, picture: await download(`/v1/files/${result.file_id}/content`) };
}

/** Return the message as a text, or as a file if it is not one. */
export async function readMessage(picture, password) {
  const file = await upload(picture);
  const job = await post("/v1/stego/extract", { file_id: file.id, password });
  const { message, message_base64: encoded } = await resultOf(job.id);
  return message ?? new Blob([Uint8Array.from(atob(encoded), (character) => character.charCodeAt(0))]);
}

/** Say how suspicious a picture is. */
export async function checkPicture(picture) {
  const file = await upload(picture);
  const job = await post("/v1/analyze", { file_id: file.id });
  return resultOf(job.id);
}

const get = async (path) => answerOf(await send("GET", path));
const post = async (path, body) => answerOf(await send("POST", path, body));

async function download(path) {
  const response = await send("GET", path);
  return response.ok ? response.blob() : answerOf(response);
}

function upload(picture, path = "/v1/files") {
  const form = new FormData();
  form.append("file", picture, "picture");
  return post(path, form);
}

/** Wait until a job is done, and return its result. */
async function resultOf(jobId) {
  for (let asked = 0; ; asked++) {
    const job = await get(`/v1/jobs/${jobId}`);
    if (job.status === "done") return job.result;
    if (job.status === "failed") throw new Problem(job.error.message);
    await pause(asked < 10 ? 250 : 1000);
  }
}

const pause = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));

async function send(method, path, body) {
  if (!token) await becomeGuest();
  const isForm = body instanceof FormData;
  const headers = body && !isForm ? { "Content-Type": "application/json" } : {};
  // If something breaks on the way, we cannot know whether the request arrived. With the same key it
  // can simply be sent again, and nothing is done twice.
  if (method === "POST") headers["Idempotency-Key"] = randomText();
  const request = { method, headers, body: body && !isForm ? JSON.stringify(body) : body };

  for (let attempt = 1; ; attempt++) {
    headers.Authorization = `Bearer ${token}`;
    try {
      const response = await fetch(path, request);
      if (response.status === 401 && attempt === 1) await becomeGuest(); // The old account is gone.
      else if (response.status === 502 && attempt < 3) await pause(500 * attempt);
      else return response;
    } catch (error) {
      if (attempt === 3) throw new Problem("The server cannot be reached. Are you online?");
      await pause(500 * attempt);
    }
  }
}

async function becomeGuest() {
  const response = await fetch("/v1/auth/guest", { method: "POST" });
  token = (await answerOf(response)).access_token;
  localStorage.setItem("token", token);
}

async function answerOf(response) {
  if (response.ok) return response.json();
  const problem = await response.json().catch(() => null);
  throw new Problem(problem?.error?.message ?? "The server has a problem. Try again in a minute.");
}

function randomText() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}
