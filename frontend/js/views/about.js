// About.
import { wordBlurMarkup } from "../effects/word-blur.js";

export const className = "";

export function render(root) {
  root.innerHTML = `
<section class="about-hero" data-reveal>
  <h1>${wordBlurMarkup(["How DermAssist works."])}</h1>
  <p>You take a photo of a skin spot. The AI compares it with thousands of checked skin images and tells you how worried to be, and shows where it looked.</p>
</section>
<section class="about-cols">
  <div data-reveal>
    <h2>What it can spot</h2>
    <ul class="spot">
      <li><i class="red"></i>Melanoma</li>
      <li><i class="red"></i>Basal cell carcinoma</li>
      <li><i class="orange"></i>Actinic keratosis</li>
      <li><i class="olive"></i>Seborrheic keratosis</li>
      <li><i class="olive"></i>Mole</li>
      <li><i class="olive"></i>Dermatofibroma</li>
      <li><i class="olive"></i>Blood vessel spot</li>
    </ul>
    <ul class="spot legend">
      <li><i class="olive"></i>Looks benign</li>
      <li><i class="orange"></i>Keep an eye on it</li>
      <li><i class="red"></i>See a doctor soon</li>
    </ul>
  </div>
  <div data-reveal>
    <h2>How well it works</h2>
    <p class="big">Caught 85 of every<br>100 melanomas</p>
    <p class="test">in a test on 1,975 photos it had never seen.</p>
    <div class="disclaimer">DermAssist is not a doctor. It can be wrong.<br>If a spot worries you, see a dermatologist.</div>
  </div>
  <div class="privacy" data-reveal>
    <h2>Your privacy</h2>
    <p>No account needed. Your photo is stored securely and used only to give you this result.</p>
  </div>
</section>`;
}
