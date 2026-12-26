/** Ties the page together: one view for each tool, pictures from the clipboard, and the program. */

import { $, all, choose, element, program } from "./ui.js";
import { prepare } from "./trace.js";
import "./tools.js";

// One view for each tool. The address remembers which one is open.

function showView() {
  const wanted = location.hash.slice(1);
  const name = document.getElementById(wanted)?.classList.contains("view") ? wanted : "trace";
  for (const view of all(".view")) view.hidden = view.id !== name;
  for (const link of all("nav a")) {
    if (link.hash === `#${name}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  scrollTo(0, 0);
}
addEventListener("hashchange", showView);
showView();

// Pictures can be pasted. Where they belong depends on what is open.

addEventListener("paste", (event) => {
  const picture = [...event.clipboardData.files].find((file) => file.type.startsWith("image/"));
  const view = $(".view:not([hidden])");
  const places = {
    trace: $("#desk").dataset.step !== "start" ? "#real" : $("#found").disabled ? "#original" : "#found",
    hide: "#cover",
    read: "#stego",
    check: "#suspect",
  };
  if (picture) choose($(places[view.id]), picture);
});

// If the program runs in the browser, it has to arrive first.

if (!program.ready) {
  const bar = element("div", { id: "bar" });
  document.body.append(bar);
  addEventListener("program", () => {
    bar.style.setProperty("--share", `${100 * program.share}%`);
    bar.hidden = program.ready;
    if (!$("#hand-out").disabled) $("#handing").textContent = program.text;
    if (program.ready) prepare().catch(() => {}); // It will be tried again when it is needed.
  });
}
