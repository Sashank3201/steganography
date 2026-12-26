/** Keeps a copy of everything that the page needs, so that it also works without internet. */

const VERSION = "page"; // Both are filled in by build.py.
const FILES = [];

addEventListener("install", (event) => event.waitUntil(keep()));
addEventListener("activate", (event) => event.waitUntil(clean()));
addEventListener("fetch", (event) => {
  const isOurs = new URL(event.request.url).origin === location.origin;
  if (isOurs && event.request.method === "GET") event.respondWith(answer(event.request));
});

async function keep() {
  const cache = await caches.open(VERSION);
  await cache.addAll(FILES); // Most of them come out of the browser's own memory.
  await skipWaiting();
}

/** Forget the files of older versions. */
async function clean() {
  const old = (await caches.keys()).filter((name) => name !== VERSION);
  await Promise.all(old.map((name) => caches.delete(name)));
  await clients.claim();
}

/** The program never changes under the same name. For everything else, newer is better. */
async function answer(request) {
  const kept = await caches.match(request, { ignoreSearch: true });
  if (kept && new URL(request.url).pathname.startsWith("/python-")) return kept;
  try {
    return await fetch(request);
  } catch (error) {
    if (kept) return kept;
    throw error;
  }
}
