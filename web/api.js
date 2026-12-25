/** Talks to the API, as a guest who is forgotten after a day. */

let token = localStorage.getItem("token");

/** Something the user should read. */
export class ApiError extends Error {}

export const get = async (path) => answerOf(await send("GET", path));
export const post = async (path, body) => answerOf(await send("POST", path, body));

export async function download(path) {
  const response = await send("GET", path);
  return response.ok ? response.blob() : answerOf(response);
}

export function upload(picture, path = "/v1/files") {
  const form = new FormData();
  form.append("file", picture, "picture");
  return post(path, form);
}

/** Wait until a job is done, and return its result. */
export async function resultOf(jobId) {
  for (let asked = 0; ; asked++) {
    const job = await get(`/v1/jobs/${jobId}`);
    if (job.status === "done") return job.result;
    if (job.status === "failed") throw new ApiError(job.error.message);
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
      if (attempt === 3) throw new ApiError("The server cannot be reached. Are you online?");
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
  throw new ApiError(problem?.error?.message ?? "The server has a problem. Try again in a minute.");
}

function randomText() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}
