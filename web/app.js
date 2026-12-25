import { ApiError, download, get, post, resultOf, upload } from "./api.js";
import { asJpeg, blend, develop, difference } from "./darkroom.js";

const PEOPLE = ["Amit, finance", "Maria, board", "Tom, law firm", "Ines, press office", "Kofi, auditor"];
const $ = (selector, parent = document) => parent.querySelector(selector);

/** Build an element. Texts are always texts, never markup, because some come from users. */
function element(tag, { on = {}, ...properties } = {}, ...children) {
  const created = Object.assign(document.createElement(tag), properties);
  for (const [event, handler] of Object.entries(on)) created.addEventListener(event, handler);
  created.append(...children);
  return created;
}

/** Do something that takes a while: no second click, a note about it, and errors in plain words. */
async function busy(place, buttons, note, work) {
  for (const button of buttons) button.disabled = true;
  place.classList.remove("error");
  place.replaceChildren(note);
  try {
    place.replaceChildren(...[(await work()) ?? ""].flat());
  } catch (error) {
    if (!(error instanceof ApiError)) console.error(error);
    place.classList.add("error");
    place.replaceChildren(error instanceof ApiError ? error.message : "Something went wrong here.");
  } finally {
    for (const button of buttons) button.disabled = false;
  }
}

// One view for each tool. The address remembers which one is open.

function showView() {
  const wanted = location.hash.slice(1);
  const name = document.getElementById(wanted)?.classList.contains("view") ? wanted : "trace";
  for (const view of document.querySelectorAll(".view")) view.hidden = view.id !== name;
  for (const link of document.querySelectorAll("nav a")) {
    const isCurrent = link.hash === `#${name}`;
    if (isCurrent) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  scrollTo(0, 0);
}
addEventListener("hashchange", showView);
showView();

// The demo

const desk = $("#desk");
const canvas = $("#picture");
const demo = { original: null, copies: [], campaign: null, boxes: [], leak: null, toPage: null };
const chosen = () => [...document.querySelectorAll("#people input:checked")].map((box) => +box.value);

$("#hand-out").addEventListener("click", (event) =>
  busy($("#status"), [event.target], "Marking five copies …", async () => {
    const page = await (await fetch("assets/sample.jpg")).blob();
    const file = await upload(page);
    const body = { name: "Project Lighthouse", file_id: file.id, recipients: PEOPLE };
    const created = await post("/v1/campaigns", body);
    await resultOf(created.job_id);
    const campaign = await get(`/v1/campaigns/${created.id}`);
    const files = await Promise.all(
      campaign.recipients.map((person) => download(`/v1/files/${person.marked_file_id}/content`)),
    );
    [demo.original, ...demo.copies] = await Promise.all([page, ...files].map(decoded));
    demo.campaign = campaign.id;
    desk.dataset.step = "choose";
    await redraw();
  }),
);

const decoded = (blob) => createImageBitmap(blob, { colorSpaceConversion: "none" });

$("#people").append(
  ...PEOPLE.map((name, index) =>
    element(
      "label",
      {},
      element("input", { type: "checkbox", value: index, checked: index === 1, on: { change: redraw } }),
      name,
    ),
  ),
);

const UNITS = { crop: "%", size: "%", quality: "", turn: "°" };
for (const name of Object.keys(UNITS)) $(`#${name}`).addEventListener("input", redraw);

let drawing = null;
let outdated = false;

/** Show what the leak looks like. If things change faster than they can be drawn, skip some. */
function redraw() {
  outdated = true;
  drawing ??= (async () => {
    while (outdated) {
      outdated = false;
      await draw();
    }
    drawing = null;
  })();
  return drawing;
}

async function draw() {
  for (const [name, unit] of Object.entries(UNITS)) $(`output[for=${name}]`).value = $(`#${name}`).value + unit;
  const people = chosen();
  $("#leak button.main").disabled = people.length === 0;
  if (people.length === 0 || demo.copies.length === 0) return;

  const page = blend(people.map((index) => demo.copies[index]));
  if ($("#show-mark").ariaPressed === "true") {
    show(difference(page, demo.original));
    $("#facts").textContent = "The mark alone, 16 times stronger.";
    return;
  }
  const share = (name) => $(`#${name}`).value / 100;
  const settings = { boxes: demo.boxes, turn: +$("#turn").value, crop: share("crop"), size: share("size") };
  const result = develop(page, settings);
  demo.leak = await asJpeg(result.canvas, share("quality"));
  demo.toPage = result.toPage;
  show(await decoded(demo.leak)); // Not the canvas, but what is really left after compressing it.
  const { width, height } = result.canvas;
  $("#facts").textContent = `${width} × ${height} pixels, ${Math.ceil(demo.leak.size / 1000)} kB.`;
}

function show(picture) {
  canvas.width = picture.width;
  canvas.height = picture.height;
  canvas.getContext("2d").drawImage(picture, 0, 0);
}

$("#show-mark").addEventListener("click", ({ target }) => {
  target.ariaPressed = target.ariaPressed !== "true";
  target.textContent = target.ariaPressed === "true" ? "Show the page" : "Show the mark";
  redraw();
});

// Dragging with a mouse or pen blacks out a part. With a finger, it scrolls.
canvas.addEventListener("pointerdown", (event) => {
  const canDraw = desk.dataset.step === "choose" && $("#show-mark").ariaPressed !== "true";
  if (!canDraw || event.pointerType === "touch" || !demo.toPage) return;
  const box = { from: pointOnPage(event), to: pointOnPage(event) };
  demo.boxes.push(box);
  canvas.setPointerCapture(event.pointerId);
  const move = (moved) => {
    box.to = pointOnPage(moved);
    redraw();
  };
  canvas.addEventListener("pointermove", move);
  canvas.addEventListener("pointerup", () => canvas.removeEventListener("pointermove", move), { once: true });
});

function pointOnPage(event) {
  const area = canvas.getBoundingClientRect();
  const x = ((event.clientX - area.left) / area.width) * canvas.width;
  const y = ((event.clientY - area.top) / area.height) * canvas.height;
  return demo.toPage.transformPoint(new DOMPoint(x, y));
}

$("#leak").addEventListener("submit", (event) => {
  event.preventDefault();
  busy($("#status"), [$("button.main", event.target)], "Looking for the leaker …", async () => {
    if ($("#show-mark").ariaPressed === "true") $("#show-mark").click();
    await redraw();
    const job = await upload(demo.leak, `/v1/campaigns/${demo.campaign}/trace`);
    showVerdict(await resultOf(job.id));
  });
});

$("#again").addEventListener("click", () => {
  desk.dataset.step = "choose";
  $("#people input").focus();
});

function showVerdict(result) {
  const names = namesIn(result);
  const verdict = $("#verdict");
  $("h1", verdict).replaceChildren(...headline(names));
  const right = String(names.sort()) === String(chosen().map((index) => PEOPLE[index]).sort());
  $(".why", verdict).textContent = names.length === 0
    ? "Too little is left of the mark, so nobody is named. That is on purpose: a wrong name would be worse than none."
    : right
      ? "That is what you picked. The server did not know: it only got the damaged picture."
      : "That is not everybody you picked.";
  $(".scores", verdict).replaceChildren(...bars(result));
  $(".risk", verdict).textContent = risk(result);
  desk.dataset.step = "result";
  verdict.focus({ preventScroll: true });
  if (innerWidth <= 820) verdict.scrollIntoView();
}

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
    bar.style.width = `${(100 * score) / longest}%`;
    const className = names.includes(recipient) ? "match" : "";
    return [
      element("span", { className }, recipient),
      element("span", {}, bar),
      element("b", { className }, `${Math.round(100 * score)}%`),
    ];
  });
}

function risk({ false_match_probability: chance }) {
  if (chance === null) return "The bars show how much of each mark was found.";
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
    const file = await upload($("#original").files[0]);
    const created = await post("/v1/campaigns", { name: "Demo", file_id: file.id, recipients: names });
    await resultOf(created.job_id);
    const campaign = await get(`/v1/campaigns/${created.id}`);
    const saved = { id: campaign.id, names, until: Date.now() + 23 * 60 * 60 * 1000 };
    localStorage.setItem("own", JSON.stringify(saved));
    allowTracing(saved);
    const kind = file.mime_type === "image/png" ? "png" : "jpg";
    const copies = campaign.recipients.map((person) =>
      element("li", {}, saver(`/v1/files/${person.marked_file_id}/content`, `${person.label}.${kind}`, person.label)),
    );
    const all = saver(`/v1/campaigns/${campaign.id}/copies`, "copies.zip", "Download all of them as a ZIP file");
    return [element("ul", {}, ...copies), all];
  });
});

/** A button that downloads something. A plain link could not prove who is asking. */
function saver(path, name, text) {
  const save = async () => saveAs(await download(path), name);
  return element("button", { type: "button", className: "plain", on: { click: save } }, text);
}

function saveAs(blob, name) {
  const link = element("a", { href: URL.createObjectURL(blob), download: name });
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
}

$("#find").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  busy($(".answer", form), [$("button", form)], "Comparing it with every copy …", async () => {
    const job = await upload($("#found").files[0], `/v1/campaigns/${form.dataset.campaign}/trace`);
    const result = await resultOf(job.id);
    return [
      element("h3", {}, ...headline(namesIn(result))),
      element("div", { className: "scores" }, ...bars(result)),
      element("p", { className: "small" }, risk(result)),
    ];
  });
});

// The other tools

function tool(name, note, work) {
  const form = $(`#${name} form`);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    busy($(`#${name} .answer`), [$("button.main", form)], note, work);
  });
}

tool("hide", "Hiding the message …", async () => {
  const cover = $("#cover").files[0] ?? (await (await fetch("assets/sample-photo.jpg")).blob());
  const file = await upload(cover);
  const { id } = await post("/v1/stego/embed", {
    file_id: file.id,
    message: $("#message").value,
    password: $("#new-password").value,
    mode: $("#hide input[name=mode]:checked").value,
  });
  const result = await resultOf(id);
  const picture = await download(`/v1/files/${result.file_id}/content`);
  const name = `picture.${picture.type === "image/png" ? "png" : "jpg"}`;
  const readBack = () => {
    const files = new DataTransfer();
    files.items.add(new File([picture], name, { type: picture.type }));
    $("#stego").files = files.files;
    location.hash = "read";
    $("#password").focus();
  };
  return [
    element("img", { src: URL.createObjectURL(picture), alt: "The picture with your message in it" }),
    element("p", {}, "Your message is in there."),
    element("button", { type: "button", on: { click: () => saveAs(picture, name) } }, "Download the picture"),
    " ",
    element("button", { type: "button", className: "plain", on: { click: readBack } }, "Try to read it"),
  ];
});

tool("read", "Looking for a message …", async () => {
  const file = await upload($("#stego").files[0]);
  const { id } = await post("/v1/stego/extract", { file_id: file.id, password: $("#password").value });
  const { message, message_base64: encoded } = await resultOf(id);
  if (message !== null) return element("pre", {}, message);
  const bytes = Uint8Array.from(atob(encoded), (character) => character.charCodeAt(0));
  const save = () => saveAs(new Blob([bytes]), "message");
  return [
    element("p", {}, "The message is a file, not a text."),
    element("button", { type: "button", on: { click: save } }, "Download it"),
  ];
});

tool("check", "Looking for traces …", async () => {
  const file = await upload($("#suspect").files[0]);
  const { id } = await post("/v1/analyze", { file_id: file.id });
  const { suspicion, checks } = await resultOf(id);
  // Rounded down, because nobody can be certain.
  const percent = (share) => `${(Math.floor(share * 1000) / 10).toFixed(1)}%`;
  const verdict = suspicion >= 0.95
    ? "Something may be hidden here. But one in twenty clean photos looks like this, too, and drawings often do."
    : "Nothing unusual. A short and carefully hidden message would not show, though.";
  return [
    element("p", { className: "number" }, percent(suspicion)),
    element("p", {}, "of clean photos look less suspicious than this one."),
    element("p", {}, verdict),
    element(
      "dl",
      {},
      ...checks.flatMap(({ name, suspicion: share, finding }) => [
        element("dt", {}, `${name}: ${share === null ? "cannot tell" : percent(share)}`),
        element("dd", {}, finding),
      ]),
    ),
  ];
});
