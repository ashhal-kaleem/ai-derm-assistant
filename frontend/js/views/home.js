// Home.
import { createTechText } from "../effects/tech-text.js";

export const className = "";

// The heading is drawn on a canvas: dashed outline, a lens that fills the glyphs
// under the pointer, specks and a measurement frame. The real words stay in the
// h1 for screen readers and copy-paste; the canvas is decoration.
const HERO_LINES = ["A second look", "at your skin."];
const NARROW = "(max-width: 700px)";

export function render(root) {
  root.innerHTML = `
<section class="home-hero">
  <div>
    <h1 class="home-title"><span class="visually-hidden">A second look at your skin.</span><span class="tech-text" id="home-tech" aria-hidden="true"></span></h1>
    <p>Photograph a spot. Our model returns a risk level, a heatmap of what it looked at, and plain next steps. It is not a diagnosis.</p>
    <div class="home-cta"><a class="btn" href="/scan">Start a scan</a><a class="find" href="/clinics">Find a dermatologist &rarr;</a></div>
  </div>
  <img src="/assets/home-arm.jpg" width="598" height="325" alt="Arm with a skin spot marked">
</section>
<section class="steps">
  <div data-reveal><b>01</b>Photograph</div>
  <div data-reveal><b>02</b>Add age and body site (optional)</div>
  <div data-reveal><b>03</b>Read the result</div>
</section>`;

  const narrow = window.matchMedia(NARROW).matches;
  // The router calls this before the next view replaces the page: without it
  // every visit to the home page would leave a frame loop running.
  return createTechText(root.querySelector("#home-tech"), {
    text: HERO_LINES,
    fontSize: narrow ? 54 : 80,
    strokeWidth: 2.2,
    reach: 170,
    specks: 14,
    labels: !narrow,
    draggable: !narrow,
  });
}
