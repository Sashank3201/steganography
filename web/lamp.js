/**
 * A lamp that shows what daylight hides.
 *
 * It is a round window to a second layer, in which it is night. What it shows is a little larger,
 * like under a magnifying glass. The browser only has to move the window one way and what is
 * behind it the other way. It never paints anything again, so this is smooth on a phone, too.
 */

const ZOOM = 1.75;
const WANDERING = 15_000; // Milliseconds. After that, it rests and saves the battery.

const isCalm = matchMedia("(prefers-reduced-motion: reduce)");

/**
 * Put a lamp over a place, and let it follow the pointer.
 *
 * When nobody moves it, it rests over a part of something, given in shares of its width and height,
 * or it is switched off. With wander, it moves around on its own until somebody takes it. It never
 * goes to what it should avoid, such as a text that somebody wants to read.
 */
export function lamp(place, night, { over = place, avoid = null, rest = [0.5, 0.5], wander = false } = {}) {
  const lens = document.createElement("div");
  lens.className = "lens";
  lens.ariaHidden = "true";
  lens.append(night);
  place.append(lens);

  let area = null; // The size of the place, and where the part to rest over is in it
  let at = null;
  let goal = null;
  let frame = 0;
  let isVisible = false;
  let stopsAt = wander ? null : 0;

  function measure() {
    const [all, part] = [place.getBoundingClientRect(), over.getBoundingClientRect()];
    if (!all.width) return; // It is hidden at the moment.
    area = { width: all.width, height: all.height, part, left: part.left - all.left, top: part.top - all.top };
    area.radius = lens.offsetWidth / 2;
    night.style.width = `${all.width}px`;
    night.style.height = `${all.height}px`;
    if (!goal) at = null;
    next();
  }

  function resting(time) {
    stopsAt ??= time + WANDERING;
    const isWandering = time < stopsAt && !isCalm.matches;
    const [x, y] = isWandering ? [Math.sin(time / 1900) * 0.1, Math.sin(time / 1300) * 0.1] : [0, 0];
    if (isWandering) next();
    return [area.left + (rest[0] + x) * area.part.width, area.top + (rest[1] + y) * area.part.height];
  }

  function move(time) {
    frame = 0;
    lens.classList.toggle("off", !goal && !rest);
    if (!area || !isVisible || (!goal && !rest)) return;
    const [x, y] = goal ?? resting(time);
    at ??= [x, y];
    const speed = isCalm.matches ? 1 : 0.16; // It has some weight, so it lags a little behind.
    at = [at[0] + (x - at[0]) * speed, at[1] + (y - at[1]) * speed];
    const { radius } = area;
    lens.style.transform = `translate3d(${at[0] - radius}px, ${at[1] - radius}px, 0)`;
    night.style.transform = `translate3d(${radius - ZOOM * at[0]}px, ${radius - ZOOM * at[1]}px, 0) scale(${ZOOM})`;
    if (Math.hypot(x - at[0], y - at[1]) > 0.3) next();
  }
  const next = () => (frame ||= requestAnimationFrame(move));

  place.addEventListener("pointermove", (event) => {
    const { left, top } = place.getBoundingClientRect();
    const isAllowed = !avoid?.contains(event.target);
    goal = isAllowed ? [event.clientX - left, event.clientY - top] : null;
    stopsAt = 0;
    next();
  });
  place.addEventListener("pointerleave", (event) => {
    if (event.pointerType === "touch" && rest) return; // A lifted finger leaves the lamp there.
    goal = null;
    if (!rest) at = null;
    next();
  });
  new IntersectionObserver(([{ isIntersecting }]) => {
    isVisible = isIntersecting;
    if (isVisible) measure();
  }).observe(place);
  new ResizeObserver(measure).observe(place);
}
