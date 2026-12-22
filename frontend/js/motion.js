// Motion layer.
//
// The .js class is set by a tiny inline script in the head so the reveal
// styles apply before the first paint. Everything here is decoration: remove
// this module and the site still works and reads the same.

const REDUCED =
  typeof window.matchMedia === "function" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

// Order matters: this is the order the eye should travel down the view.
const REVEAL = [
  "[data-reveal]",
  ".line-mask",
  "header > *",
  "main > *",
  ".scan-grid > *",
  ".clin-grid > *",
].join(", ");

export function reveal(root) {
  if (!root || REDUCED) return;
  root.querySelectorAll(REVEAL).forEach((node, index) => {
    node.style.setProperty("--d", String(index));
  });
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
