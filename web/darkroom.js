/** Damages pictures the way a leaker might. All of it happens in the browser. */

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
 * Black out parts of a page, turn it, cut off its edges and shrink it.
 *
 * Also return how to get from a point in the result back to the page.
 */
export function develop(page, { boxes, turn, crop, size }) {
  const angle = (turn * Math.PI) / 180;
  const [cos, sin] = [Math.abs(Math.cos(angle)), Math.abs(Math.sin(angle))];
  const width = page.width * cos + page.height * sin;
  const height = page.width * sin + page.height * cos;
  const canvas = blank(
    Math.max(1, Math.round(width * (1 - crop) * size)),
    Math.max(1, Math.round(height * (1 - crop) * size)),
  );
  const context = canvas.getContext("2d");
  context.fillStyle = "white";
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.imageSmoothingQuality = "high";
  context.translate(canvas.width / 2, canvas.height / 2);
  context.scale(size, size);
  context.rotate(angle);
  context.translate(-page.width / 2, -page.height / 2);
  const toPage = context.getTransform().inverse();

  context.drawImage(page, 0, 0);
  context.fillStyle = "black";
  for (const { from, to } of boxes) context.fillRect(from.x, from.y, to.x - from.x, to.y - from.y);
  return { canvas, toPage };
}

export const asJpeg = (canvas, quality) =>
  new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));

/** Show the difference between two pictures, 16 times stronger, on grey. */
export function difference(changed, original) {
  const { width, height } = original;
  const canvas = blank(width, height);
  const context = canvas.getContext("2d", { willReadFrequently: true });
  context.drawImage(original, 0, 0);
  const before = context.getImageData(0, 0, width, height).data;
  context.drawImage(changed, 0, 0);
  const result = context.getImageData(0, 0, width, height);
  for (let i = 0; i < before.length; i++) {
    if (i % 4 !== 3) result.data[i] = 128 + 16 * (result.data[i] - before[i]);
  }
  context.putImageData(result, 0, 0);
  return canvas;
}

function blank(width, height) {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  return canvas;
}
