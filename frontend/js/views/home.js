// Home.
export const className = "";

// The heading generates word by word, the ReactBits Text Generate Effect:
// each word starts blurred and transparent and settles in on a stagger. The
// spaces between words are real text nodes, not margins, so the heading still
// reads "A second look at your skin." to a screen reader and to a text copy.
const HERO_LINES = ["A second look", "at your skin."];

function generatedHeading(lines) {
  let index = 0;
  return lines
    .map((line) =>
      `<span class="gen-line">${line
        .split(" ")
        .map((word) => `<span class="gen-word" style="--i:${index++}">${word}</span>`)
        .join(" ")}</span>`
    )
    .join(" ");
}

export function render(root) {
  root.innerHTML = `
<section class="home-hero">
  <div>
    <h1>${generatedHeading(HERO_LINES)}</h1>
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
