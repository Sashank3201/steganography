/** Damages pictures the way a leaker might, and shows them under the lamp. All in the browser. */

const NIGHT = [13, 14, 40];
const GLOW = [255, 226, 20];
const FULL_GLOW = 2.5; // Of 255 steps of brightness. The mark changes hardly any pixel by more.

/** Decode a picture without changing any of its colours. */
export const decoded = (blob) => createImageBitmap(blob, { colorSpaceConversion: "none" });

/** Mix several pictures of the same size into one. */
export function blend(pictures) {
  const canvas = blank(pictures[0].width, pictures[0].height);
  const context = canvas.getContext("2d");
  pictures.forEach((picture, index) => {
    context.globalAlpha = 1 / (index + 1);
    context.drawImage(picture, 0, 0);
  });
  return canvas;
}

/**
 * Black out parts of a page, take away its colours, turn it, cut off its edges and shrink it.
 *
 * Also return how to get from a point in the result back to the page.
 */
export function develop(page, { boxes = [], turn = 0, crop = 0, size = 1, grey = false, ground = "white" }) {
  const angle = (turn * Math.PI) / 180;
  const [cos, sin] = [Math.abs(Math.cos(angle)), Math.abs(Math.sin(angle))];
  const width = page.width * cos + page.height * sin;
  const height = page.width * sin + page.height * cos;
  const canvas = blank(
    Math.max(1, Math.round(width * (1 - crop) * size)),
    Math.max(1, Math.round(height * (1 - crop) * size)),
  );
  const context = canvas.getContext("2d");
  context.fillStyle = ground;
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.imageSmoothingQuality = "high";
  context.translate(canvas.width / 2, canvas.height / 2);
  context.scale(size, size);
  context.rotate(angle);
  context.translate(-page.width / 2, -page.height / 2);
  const toPage = context.getTransform().inverse();

  context.drawImage(page, 0, 0);
  if (grey) {
    context.globalCompositeOperation = "saturation"; // Grey has none, so this takes all of it away.
    context.fillStyle = "grey";
    context.fillRect(0, 0, page.width, page.height);
    context.globalCompositeOperation = "source-over";
  }
  context.fillStyle = "black";
  for (const { from, to } of boxes) context.fillRect(from.x, from.y, to.x - from.x, to.y - from.y);
  return { canvas, toPage };
}

/**
 * Turn a canvas into a file, right away.
 *
 * The usual way, toBlob, waits until the browser has nothing else to do. That can take seconds.
 */
export function asFile(canvas, type, quality) {
  const [, data] = canvas.toDataURL(type, quality).split(",");
  return new Blob([Uint8Array.from(atob(data), (character) => character.charCodeAt(0))], { type });
}

/**
 * Show a picture under the lamp: dark, but everything that differs from the original glows.
 *
 * With evidence, a coarse grid of numbers from 0 to 1, it only glows where something was found.
 * Small changes that stand alone, like those of a hidden message, need larger dots to be seen.
 */
export async function underLamp(original, changed, { evidence = null, dots = 0 } = {}) {
  const { width, height } = original;
  const [before, after] = [pixelsOf(original), pixelsOf(changed)];
  const [night, glow] = [blank(width, height), blank(width, height)];
  const [dark, light] = [new ImageData(width, height), new ImageData(width, height)];
  const spots = [];
  for (let i = 0; i < before.length; i += 4) {
    // Take a breath every hundred thousand pixels, so that the page never freezes.
    if (i % 400_000 === 0) await new Promise((resolve) => setTimeout(resolve));
    const r = before[i];
    const g = before[i + 1];
    const b = before[i + 2];
    const brightness = 0.3 * r + 0.59 * g + 0.11 * b;
    dark.data[i] = NIGHT[0] + 0.15 * brightness;
    dark.data[i + 1] = NIGHT[1] + 0.17 * brightness;
    dark.data[i + 2] = NIGHT[2] + 0.34 * brightness;
    dark.data[i + 3] = 255;
    const dr = after[i] - r;
    const dg = after[i + 1] - g;
    const db = after[i + 2] - b;
    if (dots) {
      if (dr || dg || db) spots.push(i / 4);
      continue;
    }
    const strength = Math.min(1, Math.abs(dr + dg + db) / 3 / FULL_GLOW) ** 0.75;
    light.data[i] = GLOW[0];
    light.data[i + 1] = GLOW[1] + 20 * strength;
    light.data[i + 2] = GLOW[2] + 110 * strength * strength;
    light.data[i + 3] = 255 * strength;
  }
  night.getContext("2d").putImageData(dark, 0, 0);
  const context = glow.getContext("2d");
  if (dots) {
    const star = starOf(dots);
    for (const spot of spots) {
      context.drawImage(star, (spot % width) - star.width / 2, Math.floor(spot / width) - star.height / 2);
    }
  } else context.putImageData(light, 0, 0);

  if (evidence) {
    context.globalCompositeOperation = "destination-in";
    context.imageSmoothingQuality = "high";
    context.drawImage(cloud(evidence), 0, 0, width, height);
  }
  const canvas = night.getContext("2d");
  if (!dots) {
    // A soft light around everything that glows: the glow, made tiny and stretched again.
    const halo = blank(Math.ceil(width / 20), Math.ceil(height / 20));
    halo.getContext("2d").imageSmoothingQuality = "high";
    halo.getContext("2d").drawImage(glow, 0, 0, halo.width, halo.height);
    canvas.imageSmoothingQuality = "high";
    canvas.globalAlpha = 0.6;
    canvas.drawImage(halo, 0, 0, width, height);
    canvas.globalAlpha = 1;
  }
  canvas.drawImage(glow, 0, 0);
  return { canvas: night, changes: spots.length };
}

/** Draw a dot of this size with a soft light around it. */
function starOf(size) {
  const star = blank(6 * size, 6 * size);
  const context = star.getContext("2d");
  const light = context.createRadialGradient(3 * size, 3 * size, 0, 3 * size, 3 * size, 3 * size);
  light.addColorStop(0, "rgb(255 250 200)");
  light.addColorStop(0.16, `rgb(${GLOW})`);
  light.addColorStop(0.2, `rgb(${GLOW} / .3)`.replaceAll(",", " "));
  light.addColorStop(1, `rgb(${GLOW} / 0)`.replaceAll(",", " "));
  context.fillStyle = light;
  context.fillRect(0, 0, star.width, star.height);
  return star;
}

/** Turn a grid of numbers into a tiny picture, whose opacity says how much was found. */
function cloud(grid) {
  const canvas = blank(grid[0].length, grid.length);
  const pixels = new ImageData(canvas.width, canvas.height);
  const most = Math.max(...grid.flat(), 0.01);
  grid.flat().forEach((share, index) => {
    pixels.data[4 * index + 3] = 255 * Math.sqrt(share / most);
  });
  canvas.getContext("2d").putImageData(pixels, 0, 0);
  return canvas;
}

function pixelsOf(picture) {
  const canvas = blank(picture.width, picture.height);
  const context = canvas.getContext("2d", { willReadFrequently: true });
  context.drawImage(picture, 0, 0);
  return context.getImageData(0, 0, picture.width, picture.height).data;
}

export function blank(width, height) {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  return canvas;
}

/** Put a picture on a canvas of the page. */
export function show(canvas, picture) {
  canvas.width = picture.width;
  canvas.height = picture.height;
  canvas.getContext("2d").drawImage(picture, 0, 0);
}
