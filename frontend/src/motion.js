// Motion layer.
//
// The .js class is set by a tiny inline script in the head so the reveal
// styles apply before the first paint. Everything here is decoration: remove
// this module and the site still works and reads the same.

const REDUCED =
  typeof window.matchMedia === "function" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

// The two pointer effects below follow a mouse. A touch screen has no hover to
// follow, so nothing is attached there and the elements keep their plain look.
const FINE_POINTER =
  typeof window.matchMedia === "function" &&
  window.matchMedia("(hover: hover) and (pointer: fine)").matches;

// Order matters: this is the order the eye should travel down the view.
const REVEAL = "[data-reveal]";

export function reveal(root) {
  if (!root || REDUCED) return;
  root.querySelectorAll(REVEAL).forEach((node, index) => {
    node.style.setProperty("--d", String(index));
  });
}

// Spotlight: the pointer lights the clinic card it is over. One listener on
// the list instead of one per card, so a re-render of the results keeps
// working without re-attaching anything. The light itself is CSS; this only
// reports where the pointer is, as two custom properties on the card.
export function spotlight(root) {
  if (!root || REDUCED || !FINE_POINTER) return () => {};
  const onMove = (event) => {
    const card = event.target.closest && event.target.closest(".clinic");
    if (!card || !root.contains(card)) return;
    const box = card.getBoundingClientRect();
    card.style.setProperty("--mx", event.clientX - box.left + "px");
    card.style.setProperty("--my", event.clientY - box.top + "px");
  };
  root.addEventListener("pointermove", onMove);
  return () => root.removeEventListener("pointermove", onMove);
}

// Dot grid: the same idea for the scan target. The dots are the empty state's
// texture; the pointer brightens the ones around it.
export function dotGrid(el) {
  if (!el || REDUCED || !FINE_POINTER) return () => {};
  const onMove = (event) => {
    const box = el.getBoundingClientRect();
    el.style.setProperty("--gx", event.clientX - box.left + "px");
    el.style.setProperty("--gy", event.clientY - box.top + "px");
  };
  el.addEventListener("pointermove", onMove);
  return () => el.removeEventListener("pointermove", onMove);
}

// Magnet: the hero's primary action leans toward the pointer as it comes near
// and eases back when it leaves. Fine pointers only: a touch screen has no
// pointer to lean toward, so nothing is attached and the button stays put. The
// element moves through `translate`, not `transform`, so the hover lift and the
// press scale the button already has keep working untouched.
const MAGNET_REACH = 60; // px past the button's own box
const MAGNET_PULL = 6; // px of lean at its strongest

export function magnet(el) {
  if (!el || REDUCED || !FINE_POINTER) return () => {};
  const zone = el.closest(".home-hero") || el.parentElement || el;
  let pointerX = 0;
  let pointerY = 0;
  let offsetX = 0;
  let offsetY = 0;
  let frame = 0;

  function release() {
    if (frame) {
      cancelAnimationFrame(frame);
      frame = 0;
    }
    offsetX = 0;
    offsetY = 0;
    el.classList.remove("magnet-live");
    el.style.translate = "0px 0px";
  }

  function follow() {
    frame = 0;
    const box = el.getBoundingClientRect();
    // The box already contains the offset we applied, so take it back out
    // before working out where the button rests.
    const centreX = box.left + box.width / 2 - offsetX;
    const centreY = box.top + box.height / 2 - offsetY;
    const dx = pointerX - centreX;
    const dy = pointerY - centreY;
    const reach = Math.max(box.width, box.height) / 2 + MAGNET_REACH;
    const distance = Math.hypot(dx, dy);
    if (distance > reach) {
      release();
      return;
    }
    // The lean grows with the distance between the pointer and the button's
    // centre and stops at MAGNET_PULL, so the button leans toward the pointer
    // without chasing it, and sits still when the pointer is on its centre.
    const gain = MAGNET_PULL / (reach * 0.8);
    offsetX = Math.max(-MAGNET_PULL, Math.min(MAGNET_PULL, dx * gain));
    offsetY = Math.max(-MAGNET_PULL, Math.min(MAGNET_PULL, dy * gain));
    el.classList.add("magnet-live");
    el.style.translate = offsetX.toFixed(2) + "px " + offsetY.toFixed(2) + "px";
  }

  const onMove = (event) => {
    pointerX = event.clientX;
    pointerY = event.clientY;
    if (!frame) frame = requestAnimationFrame(follow);
  };

  zone.addEventListener("pointermove", onMove);
  zone.addEventListener("pointerleave", release);
  zone.addEventListener("pointercancel", release);
  return () => {
    zone.removeEventListener("pointermove", onMove);
    zone.removeEventListener("pointerleave", release);
    zone.removeEventListener("pointercancel", release);
    release();
  };
}

// The analyse wait. There is no real progress to report, so the bar eases
// toward 92% and waits there until the request finishes or fails.
export function startProgress(bar) {
  if (!bar || REDUCED) return () => {};
  const fill = bar.firstElementChild;
  const steps = [18, 38, 57, 71, 82, 88, 92];
  bar.classList.remove("hidden");
  let index = 0;
  fill.style.width = steps[0] + "%";
  const timer = setInterval(() => {
    index = Math.min(index + 1, steps.length - 1);
    fill.style.width = steps[index] + "%";
  }, 1900);
  return () => {
    clearInterval(timer);
    bar.classList.add("hidden");
    fill.style.width = "0%";
  };
}
