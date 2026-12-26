/** Small helpers that every part of the page needs. */

import { Problem } from "./api.js";

export const $ = (selector, parent = document) => parent.querySelector(selector);
export const all = (selector, parent = document) => [...parent.querySelectorAll(selector)];

/** Build an element. Texts are always texts, never markup, because some come from users. */
export function element(tag, { on = {}, ...properties } = {}, ...children) {
  const created = Object.assign(document.createElement(tag), properties);
  for (const [event, handler] of Object.entries(on)) created.addEventListener(event, handler);
  created.append(...children);
  return created;
}

/** How much of the program has arrived, if it runs in the browser. With a server, nothing has to. */
export const program = { ready: document.documentElement.dataset.runs === "server", share: 0, text: "" };

addEventListener("program", ({ detail: { state, done, total } }) => {
  const megabytes = (bytes) => Math.round(bytes / 1e6);
  const texts = {
    loading: `Getting ready: ${megabytes(done)} of ${megabytes(total)} MB. Only the first time.`,
    starting: "Starting the program …",
    ready: "",
    kept: "Ready. From now on, it even works without internet.",
    failed: "The program could not be loaded. Reload the page, or try a newer browser.",
  };
  program.ready = ["ready", "kept"].includes(state);
  program.text = texts[state];
  program.share = state === "loading" ? done / total : 1;
});

/** Do something that takes a while: no second click, a note about it, and errors in plain words. */
export async function busy(place, buttons, note, work) {
  for (const button of buttons) button.disabled = true;
  place.classList.remove("error");
  const announce = () => place.replaceChildren(program.ready ? note : `${program.text} Then it goes on by itself.`);
  announce();
  addEventListener("program", announce);
  try {
    const result = await work();
    removeEventListener("program", announce);
    place.replaceChildren(...[result ?? ""].flat());
  } catch (error) {
    if (!(error instanceof Problem)) console.error(error);
    place.classList.add("error");
    place.replaceChildren(error instanceof Problem ? error.message : "Something went wrong here.");
  } finally {
    removeEventListener("program", announce);
    for (const button of buttons) button.disabled = false;
  }
}

/** A button that downloads something. A plain link could not prove who is asking. */
export function saver(text, load, name) {
  const save = async () => saveAs(await load(), name);
  return element("button", { type: "button", className: "plain", on: { click: save } }, text);
}

export const ENDINGS = { "image/png": ".png", "image/jpeg": ".jpg", "application/zip": ".zip" };

export function saveAs(blob, name) {
  const file = name + (ENDINGS[blob.type] ?? "");
  const link = element("a", { href: URL.createObjectURL(blob), download: file });
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
}

/** Put a file into a field, as if somebody had chosen it. */
export function choose(input, file) {
  const files = new DataTransfer();
  files.items.add(file);
  input.files = files.files;
  input.dispatchEvent(new Event("change", { bubbles: true }));
}

/** Every field for a picture also takes files that are dropped on it, and shows what it got. */
for (const place of all(".drop")) {
  const input = $("input", place);
  const hint = $(".hint", place);
  const before = [...hint.childNodes];

  input.addEventListener("change", () => {
    const [file] = input.files;
    URL.revokeObjectURL($("img", place)?.src);
    $("img", place)?.remove();
    place.classList.toggle("full", Boolean(file));
    if (!file) return hint.replaceChildren(...before);
    const noPicture = ({ target }) => target.remove();
    place.prepend(element("img", { src: URL.createObjectURL(file), alt: "", on: { error: noPicture } }));
    hint.replaceChildren(element("b", {}, file.name), ` ${Math.ceil(file.size / 1000).toLocaleString("en")} kB`);
  });
  place.addEventListener("dragover", (event) => {
    event.preventDefault();
    place.classList.add("over");
  });
  for (const over of ["dragleave", "drop"]) place.addEventListener(over, () => place.classList.remove("over"));
  place.addEventListener("drop", (event) => {
    event.preventDefault();
    const [file] = event.dataTransfer.files;
    if (file && !input.disabled) choose(input, file);
  });
}

/** Change the page smoothly, if the browser can and the visitor likes movement. */
export async function smoothly(change) {
  const isCalm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (isCalm || !document.startViewTransition) return change();
  const transition = document.startViewTransition(change);
  transition.ready.catch(() => {}); // Then there is no animation, which is fine.
  await transition.updateCallbackDone;
}
