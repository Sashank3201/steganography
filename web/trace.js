/** Hand out copies, leak one, and find out whose it was. First with a sample, then with your own. */

import { markCopies, picturesOf, traceLeak } from "./api.js";
import { asFile, blend, decoded, develop, show, underLamp } from "./darkroom.js";
import { lamp } from "./lamp.js";
import { $, all, busy, element, saveAs, saver, smoothly } from "./ui.js";

const PEOPLE = ["Amit, finance", "Maria, board", "Tom, law firm", "Ines, press office", "Kofi, auditor"];
const PRESETS = {
  none: { crop: 0, size: 100, quality: 95, turn: 0, grey: false },
  chat: { crop: 0, size: 60, quality: 45, turn: 0, grey: false },
  scan: { crop: 4, size: 70, quality: 55, turn: 1.5, grey: true },
  wreck: { crop: 25, size: 50, quality: 30, turn: -6, grey: true },
};
const UNITS = { crop: "%", size: "%", quality: "", turn: "°" };

const desk = $("#desk");
const sheet = $("#sheet");
const demo = { campaign: null, original: null, copies: [], boxes: [], leak: null, toPage: null, tries: 0, caught: 0 };
const firstName = (name) => name.split(",")[0];
const chosen = () => all("#people input:checked").map((box) => +box.value);

// The first screen. Its lamp shows a second one, in which it is night.

const poster = $("#poster");
const night = $(".layer", poster).cloneNode(true);
night.classList.add("night");
night.inert = true;
for (const copied of all("[id], [role]", night)) ["id", "role"].forEach((name) => copied.removeAttribute(name));
for (const page of all("img", night)) page.src = "assets/under-the-lamp.webp";
lamp(poster, night, { over: $(".fan", poster), avoid: $(".lead", poster), rest: [0.48, 0.52], wander: true });
lamp(sheet, $("#night"), { rest: null });
sheet.append(element("span", { className: "beam" }));

/** Go to another step, and tell people who cannot see it. */
async function toStep(step, start) {
  await smoothly(() => {
    desk.dataset.step = step;
    scrollTo(0, 0);
  });
  start.focus({ preventScroll: true });
}

let copies = null;
let isPrepared = false;

/** Mark the sample for five people. Remember it, so that it only happens once. */
function makeCopies() {
  copies ??= (async () => {
    const page = await (await fetch("assets/sample.jpg")).blob();
    const campaign = await markCopies(page, PEOPLE);
    const files = await Promise.all(campaign.copies.map((copy) => copy.load()));
    const [original, ...marked] = await Promise.all([campaign.original ?? page, ...files].map(decoded));
    Object.assign(demo, { campaign: campaign.id, original, copies: marked });
  })();
  copies.catch(() => (copies = null));
  return copies;
}

/** Nobody should have to wait, so begin while the visitor is still reading. */
export async function prepare() {
  if (isPrepared) return;
  isPrepared = true;
  await makeCopies();
  // From now on, the lamp shows the marks that were made for this visitor a moment ago.
  for (const [index, page] of all("img", night).entries()) {
    if (desk.dataset.step !== "start") return;
    const { canvas } = await underLamp(demo.original, demo.copies[index]);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/webp", 0.7));
    page.src = URL.createObjectURL(blob);
  }
}

$("#hand-out").addEventListener("click", (event) =>
  busy($("#handing"), [event.target], "Marking five copies …", async () => {
    await makeCopies();
    await redraw();
    for (const [index, thumb] of all("#people canvas").entries()) {
      const { width, height } = thumb.getBoundingClientRect();
      const small = develop(demo.copies[index], { size: 200 / demo.copies[index].width });
      show(thumb, small.canvas, width, height);
    }
    await toStep("choose", $("#leak h1"));
  }),
);

// You are the leaker

$("#people").append(
  ...PEOPLE.map((name, index) =>
    element(
      "label",
      {},
      element("input", { type: "checkbox", value: index, checked: index === 1, on: { change: redraw } }),
      element("canvas", { width: 200, height: 217 }),
      element("span", {}, name),
    ),
  ),
);
for (const name of [...Object.keys(UNITS), "grey"]) $(`#${name}`).addEventListener("input", redraw);

$(".presets").addEventListener("click", ({ target }) => {
  const preset = PRESETS[target.dataset.preset];
  if (!preset) return;
  for (const name of Object.keys(UNITS)) $(`#${name}`).value = preset[name];
  $("#grey").checked = preset.grey;
  if (target.dataset.preset === "none") demo.boxes = [];
  redraw();
});

let drawing = null;
let outdated = false;

/** Show what the leak looks like. If things change faster than they can be drawn, skip some. */
function redraw() {
  outdated = true;
  sheet.setAttribute("aria-busy", "true");
  drawing ??= (async () => {
    while (outdated) {
      outdated = false;
      await draw();
    }
  })().finally(() => {
    drawing = null;
    sheet.setAttribute("aria-busy", "false");
  });
  return drawing;
}

async function draw() {
  for (const [name, unit] of Object.entries(UNITS)) {
    const slider = $(`#${name}`);
    $(`output[for=${name}]`).value = slider.value + unit;
    slider.style.setProperty("--at", `${(100 * (slider.value - slider.min)) / (slider.max - slider.min)}%`);
  }
  $("#undo").hidden = demo.boxes.length === 0;
  for (const extra of all(".stamp, .photo", sheet)) extra.remove();
  const people = chosen();
  for (const button of [$("#leak button.main"), $("#save-copy")]) button.disabled = people.length === 0;
  if (people.length === 0 || demo.copies.length === 0) return;

  const page = pageOf(people);
  const share = (name) => $(`#${name}`).value / 100;
  const settings = { boxes: demo.boxes, turn: +$("#turn").value, crop: share("crop"), size: share("size") };
  const result = develop(page, { ...settings, grey: $("#grey").checked });
  demo.leak = asFile(result.canvas, "image/jpeg", share("quality"));
  demo.toPage = result.toPage;
  show($("#picture"), await decoded(demo.leak)); // Not the canvas, but what is really left of it.
  show($("#night"), develop(await nightOf(people, page), { ...settings, ground: "rgb(13 14 40)" }).canvas);
  const { width, height } = result.canvas;
  $("#facts").textContent = isNight()
    ? "The real mark on this copy. Its changes are too small to see, so here they glow."
    : `${width} × ${height} pixels, ${Math.ceil(demo.leak.size / 1000)} kB`;
}

const pageOf = (people) => blend(people.map((index) => demo.copies[index]));

const nights = { key: null, canvas: null };
async function nightOf(people, page) {
  const key = demo.campaign + people;
  if (nights.key !== key) Object.assign(nights, { key, canvas: (await underLamp(demo.original, page)).canvas });
  return nights.canvas;
}

const isNight = () => $("#show-mark").ariaPressed === "true";
$("#show-mark").addEventListener("click", () => light(!isNight()));

function light(off) {
  $("#show-mark").ariaPressed = String(off);
  $("#show-mark").textContent = off ? "Show the page" : "Show the mark";
  $("#stage").classList.toggle("dark", off);
  redraw();
}

// Dragging over the page blacks out a part. With a finger, only after pressing the button for it.

sheet.addEventListener("pointerdown", (event) => {
  const isTouch = event.pointerType === "touch";
  if (desk.dataset.step !== "choose" || isNight() || !demo.toPage) return;
  if (isTouch && $("#black-out").ariaPressed !== "true") return;
  const box = { from: pointOnPage(event), to: pointOnPage(event) };
  demo.boxes.push(box);
  sheet.setPointerCapture(event.pointerId);
  sheet.classList.add("drawing");
  const move = (moved) => {
    box.to = pointOnPage(moved);
    redraw();
  };
  const stop = () => {
    sheet.removeEventListener("pointermove", move);
    sheet.classList.remove("drawing");
    const isClick = Math.hypot(box.to.x - box.from.x, box.to.y - box.from.y) < 8;
    if (isClick) demo.boxes = demo.boxes.filter((other) => other !== box);
    redraw();
  };
  sheet.addEventListener("pointermove", move);
  for (const end of ["pointerup", "pointercancel"]) sheet.addEventListener(end, stop, { once: true });
});

function pointOnPage(event) {
  const canvas = $("#picture");
  const area = canvas.getBoundingClientRect();
  const x = ((event.clientX - area.left) / area.width) * canvas.width;
  const y = ((event.clientY - area.top) / area.height) * canvas.height;
  return demo.toPage.transformPoint(new DOMPoint(x, y));
}

$("#black-out").addEventListener("click", ({ target }) => {
  target.ariaPressed = String(target.ariaPressed !== "true");
  sheet.classList.toggle("drawable", target.ariaPressed === "true");
});
$("#undo").addEventListener("click", () => {
  demo.boxes.pop();
  redraw();
});

// Find the leaker

$("#leak").addEventListener("submit", (event) => {
  event.preventDefault();
  busy($("#status"), [$("button.main", event.target)], "Looking for the leaker …", async () => {
    if (isNight()) light(false);
    await redraw();
    await find(demo.leak, chosen().map((index) => PEOPLE[index]));
  });
});

$("#save-copy").addEventListener("click", () =>
  saveAs(asFile(pageOf(chosen()), "image/png"), "Project Lighthouse"),
);

$("#real").addEventListener("change", ({ target }) => {
  const [leak] = target.files;
  if (leak) busy($("#real-status"), [target], "Looking for the leaker …", () => find(leak));
});
$("#real-leak").addEventListener("submit", (event) => event.preventDefault());

/** Trace a leak. If the visitor picked somebody, compare that with the result. */
async function find(leak, picked = null) {
  sheet.classList.add("searching");
  try {
    const result = await traceLeak(demo.campaign, leak);
    await showEvidence(result, leak);
    showVerdict(result, picked);
  } finally {
    sheet.classList.remove("searching");
  }
  await toStep("result", $("#verdict"));
}

/** Lay the mark that was found over the page, as bright as there is evidence for it. */
async function showEvidence(result, leak) {
  const names = namesIn(result);
  const page = names.length ? pageOf(names.map((name) => PEOPLE.indexOf(name))) : demo.original;
  demo.dark ??= (await underLamp(demo.original, demo.original)).canvas;
  const lit = await underLamp(demo.original, page, result);
  show($("#picture"), demo.dark);
  show($("#night"), lit.canvas);
  $("#picture").ariaLabel = names.length ? "The page, with a glow where the mark was found" : "The page, without any trace of a mark";
  $("#facts").textContent = names.length
    ? "The mark glows where it was found in your leak. What you cut off or blacked out stays dark."
    : "Not enough is left of any mark.";
  const photo = element("img", { src: URL.createObjectURL(leak), alt: "Your leak" });
  sheet.append(element("div", { className: "photo" }, photo, element("span", { ariaHidden: "true" }, "Your leak")));
  if (names.length === 1) sheet.append(element("span", { className: "stamp", ariaHidden: "true" }, `${firstName(names[0])}’s copy`));
}

function showVerdict(result, picked) {
  const names = namesIn(result);
  const verdict = $("#verdict");
  $("h1", verdict).replaceChildren(...headline(names));
  $(".why", verdict).textContent = reason(names, picked);
  $(".scores", verdict).replaceChildren(...bars(result));
  $(".risk", verdict).textContent = risk(result);
  demo.tries += 1;
  demo.caught += names.length > 0;
  $(".record", verdict).textContent = demo.tries > 1 ? `You tried ${demo.tries} times and were caught ${demo.caught} times.` : "";
}

function reason(names, picked) {
  if (names.length === 0) {
    return "Too little is left of the mark, so nobody is named. That is on purpose: a wrong name would be worse than none. But look at what you had to do to the page to get there.";
  }
  if (!picked) return "The program got nothing but the picture that you brought.";
  return String([...names].sort()) === String([...picked].sort())
    ? "That is what you picked. The program did not know: it only got the damaged picture."
    : "That is not everybody you picked.";
}

$("#again").addEventListener("click", async () => {
  $("#picture").ariaLabel = "The page as you leak it";
  await redraw();
  await toStep("choose", $("#leak h1"));
});

const namesIn = (result) =>
  [result.best_match, ...result.other_matches].filter(Boolean).map((match) => match.recipient);

function headline(names) {
  if (names.length === 0) return ["No reliable match"];
  const marked = names.map((name) => element("mark", {}, name));
  const start = names.length === 1 ? "It was the copy of " : "It was blended from the copies of ";
  return [start, ...marked.flatMap((name, i) => (i ? [i < marked.length - 1 ? ", " : " and ", name] : [name]))];
}

function bars(result) {
  const names = namesIn(result);
  // Marks of damaged pictures are weak, but bars should not look long when nothing was found.
  const longest = Math.max(0.2, ...result.scores.map(({ score }) => score));
  return result.scores.flatMap(({ recipient, score }) => {
    const bar = element("i");
    bar.style.setProperty("--share", `${(100 * score) / longest}%`);
    const className = names.includes(recipient) ? "match" : "";
    return [
      element("span", { className }, recipient),
      element("span", { className }, bar),
      element("b", { className }, `${Math.round(100 * score)}%`),
    ];
  });
}

function risk({ false_match_probability: chance }) {
  if (!chance) return "The bars show how much of each mark was found.";
  const odds = chance <= 1e-12 ? "a trillion" : Math.floor(1 / chance).toLocaleString("en");
  return `The bars show how much of each mark was found. The risk of naming somebody by accident is at most one in ${odds}.`;
}

// Tracing pictures of one's own

const own = JSON.parse(localStorage.getItem("own") ?? "null");
if (own && own.until > Date.now()) allowTracing(own);

function allowTracing({ id, names }) {
  const form = $("#find");
  form.dataset.campaign = id;
  for (const control of form.elements) control.disabled = false;
  $(".answer", form).textContent = `Compares it with the copies of ${names.join(", ")}.`;
}

$("#mark").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  busy($(".answer", form), [$("button", form)], "Making the copies …", async () => {
    const names = $("#names").value.split("\n").map((name) => name.trim()).filter(Boolean);
    const campaign = await markCopies($("#original").files[0], names, { remember: true });
    const saved = { id: campaign.id, names, until: Date.now() + 23 * 60 * 60 * 1000 };
    localStorage.setItem("own", JSON.stringify(saved));
    allowTracing(saved);
    const list = campaign.copies.map(({ name, load }) => element("li", {}, saver(name, load, name)));
    return [
      element("p", {}, "Done. They all look the same, but each one has its own mark:"),
      element("ul", {}, ...list),
      saver("Download all of them as a ZIP file", campaign.loadAll, "copies"),
    ];
  });
});

$("#find").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  busy($(".answer", form), [$("button", form)], "Comparing it with every copy …", async () => {
    const result = await traceLeak(form.dataset.campaign, $("#found").files[0]);
    const picture = await evidenceOf(form.dataset.campaign, result).catch(() => null);
    return [
      element("h3", {}, ...headline(namesIn(result))),
      element("div", { className: "scores" }, ...bars(result)),
      element("p", { className: "small" }, risk(result)),
      ...(picture ? [element("figure", {}, picture, element("figcaption", {}, "Where the mark was found"))] : []),
    ];
  });
});

/** Draw the evidence for a picture of one's own, if this browser still has it. */
async function evidenceOf(campaign, result) {
  const pictures = result.best_match && (await picturesOf(campaign, namesIn(result)));
  if (!pictures) return null;
  const [original, ...marked] = await Promise.all([pictures.original, ...pictures.copies].map(decoded));
  if (original.width * original.height > 9_000_000) return null; // Too much for a small phone.
  return (await underLamp(original, blend(marked), result)).canvas;
}
