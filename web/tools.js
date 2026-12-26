/** Hide a message in a picture, read it again, and look for traces of one. */

import { checkPicture, hideMessage, readMessage } from "./api.js";
import { decoded, show, underLamp } from "./darkroom.js";
import { lamp } from "./lamp.js";
import { $, all, busy, choose, element, ENDINGS, saveAs } from "./ui.js";

function tool(name, note, work) {
  const form = $(`#${name}-form`);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    busy($(".answer", form), [$("button.main", form)], note, work);
  });
}

const samplePhoto = async () => (await fetch("assets/sample-photo.jpg")).blob();
const asFile = (blob, name) => new File([blob], name + ENDINGS[blob.type], { type: blob.type });

// Hide

const result = $("#hide .result");
const [day, night] = [element("canvas"), element("canvas", { className: "night" })];
const sheet = element("figure", { className: "sheet lamp" }, day);
const another = element("button", { type: "button", className: "plain", on: { click: startAgain } }, "Use another picture");
result.append(sheet, element("div", { className: "tools" }, element("p"), another));
lamp(sheet, night, { rest: [0.7, 0.6], wander: true });

function startAgain() {
  result.hidden = true;
  $("#hide .drop").hidden = false;
}

tool("hide", "Hiding the message …", async () => {
  const mode = $("#hide input[name=mode]:checked").value;
  const cover = $("#cover").files[0] ?? (await samplePhoto());
  const { picture, before } = await hideMessage(cover, $("#message").value, $("#new-password").value, mode);
  const [original, changed] = await Promise.all([before, picture].map(decoded));
  const { canvas, changes } = await underLamp(original, changed, { dots: Math.max(3, Math.round(original.width / 260)) });
  show(day, changed);
  show(night, canvas);
  $("p", result).textContent = "Under the lamp, every pixel that changed is a dot.";
  $("#hide .drop").hidden = true;
  result.hidden = false;

  const readBack = () => {
    choose($("#stego"), asFile(picture, "picture"));
    location.hash = "read";
    $("#password").focus();
  };
  const count = (number) => number.toLocaleString("en");
  return [
    element("p", {}, `Your message is in there. It changed ${count(changes)} of ${count(original.width * original.height)} pixels, so little that nobody can see it. Send the picture as a file: saving it again destroys the message.`),
    element("button", { type: "button", on: { click: () => saveAs(picture, "picture") } }, "Download the picture"),
    " ",
    element("button", { type: "button", className: "plain", on: { click: readBack } }, "Try to read it"),
  ];
});

// Read

tool("read", "Looking for a message …", async () => {
  const message = await readMessage($("#stego").files[0], $("#password").value);
  if (typeof message === "string") return element("pre", {}, message);
  const save = () => saveAs(message, "message");
  return [
    element("p", {}, "The message is a file, not a text."),
    element("button", { type: "button", on: { click: save } }, "Download it"),
  ];
});

// Check

tool("check", "Looking for traces …", async () => {
  const { suspicion, checks } = await checkPicture($("#suspect").files[0]);
  // Rounded down, because nobody can be certain.
  const percent = (share) => `${(Math.floor(share * 1000) / 10).toFixed(1)}%`;
  const isSuspicious = suspicion >= 0.95;
  const verdict = isSuspicious
    ? "Something may be hidden here. But one in twenty clean photos looks like this, too, and drawings often do."
    : "Nothing unusual. A short and carefully hidden message would not show, though.";
  const dots = Array.from({ length: 100 }, (_, i) => element("i", { className: i < Math.floor(100 * suspicion) ? "less" : "" }));
  return [
    element("p", { className: "number" }, percent(suspicion)),
    element("p", {}, "of clean photos look less suspicious than this one."),
    element("div", { className: "dots", ariaHidden: "true" }, ...dots),
    element("p", {}, element(isSuspicious ? "mark" : "b", {}, verdict.split(". ")[0] + "."), ` ${verdict.split(". ").slice(1).join(". ")}`),
    element(
      "dl",
      {},
      ...checks.flatMap(({ name, suspicion: share, finding }) => [
        element("dt", {}, `${name}: ${typeof share === "number" ? percent(share) : "cannot tell"}`),
        element("dd", {}, finding),
      ]),
    ),
  ];
});

for (const button of all("#check [data-sample]")) {
  button.addEventListener("click", async () => {
    const isSecret = button.dataset.sample === "secret";
    const note = isSecret ? "Hiding a long message in a photo …" : "Getting the photo …";
    const buttons = all("#check button");
    await busy($("#check .answer"), buttons, note, async () => {
      const photo = await asPng(await samplePhoto());
      const picture = isSecret ? await withSecret(photo) : photo;
      choose($("#suspect"), asFile(picture, isSecret ? "with a secret" : "innocent"));
    });
    if ($("#suspect").files[0]) $("#check-form").requestSubmit();
  });
}

/** Without a server, only PNG files can be checked. With one, the result is easier to compare. */
async function asPng(photo) {
  const canvas = element("canvas");
  show(canvas, await decoded(photo));
  return new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
}

/** Hide random letters, enough of them for a detector to notice. */
async function withSecret(photo) {
  const letters = Array.from(crypto.getRandomValues(new Uint8Array(40_000)), (byte) => String.fromCharCode(97 + (byte % 26)));
  const { picture } = await hideMessage(photo, letters.join(""), crypto.randomUUID(), "secret");
  return picture;
}
