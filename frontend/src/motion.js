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
