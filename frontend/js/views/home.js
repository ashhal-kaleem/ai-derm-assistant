// Home.
export const className = "";

export function render(root) {
  root.innerHTML = `
<section class="home-hero">
  <div>
    <h1><span class="line-mask"><span>A second look</span></span><span class="line-mask"><span>at your skin.</span></span></h1>
    <p>Photograph a spot. Our model returns a risk level, a heatmap of what it looked at, and plain next steps. It is not a diagnosis.</p>
    <div class="home-cta"><a class="btn" href="/scan">Start a scan</a><a class="find" href="/clinics">Find a dermatologist &rarr;</a></div>
  </div>
  <img src="/assets/hero.svg" width="598" height="325" alt="Illustration of a mole being examined">
</section>
<section class="steps">
  <div data-reveal><b>01</b>Photograph</div>
  <div data-reveal><b>02</b>Add age and body site (optional)</div>
  <div data-reveal><b>03</b>Read the result</div>
</section>`;
}
