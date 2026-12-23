// Home.
import { wordBlurMarkup } from "../effects/word-blur.js";

export const className = "";

// The heading generates word by word; the effect lives in js/effects/word-blur.js.
const HERO_LINES = ["A second look", "at your skin."];

export function render(root) {
  root.innerHTML = `
<section class="home-hero">
  <div>
    <h1>${wordBlurMarkup(HERO_LINES)}</h1>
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
}
