import TechText from "../components/TechText.jsx";
import homeArm from "../../assets/home-arm.jpg";

// The heading is drawn on a canvas by React Bits' TechText (components/TechText.jsx):
// solid serif type that turns each letter into its dashed outline under the
// pointer, with a measurement frame and size label. The real words stay in a
// visually-hidden span inside the h1, so the heading is still selectable text and
// reads as one sentence to a screen reader; the canvases are decoration and are
// hidden from the accessibility tree.
const NARROW = "(max-width: 700px)";

const LINES = ["A second look", "at your skin."];

export default function Home() {
  const narrow = window.matchMedia(NARROW).matches;

  // TechText draws one line at a time, so the heading is two instances. Each
  // line gets its own container height in pages.css (.tech-line-1/.tech-line-2),
  // sized so both lines come out at the size the heading is designed for: 94px
  // on desktop, 54px on phones, the same on both lines. sweep keeps the reveal
  // travelling along the line when the pointer is away, which is what the
  // original does; letterSpacing stays at the component default, which is what
  // the old port drew with.
  const props = {
    fontWeight: 400,
    fontSize: narrow ? 54 : 94,
    letterSpacing: -0.05,
    align: "left",
    reveal: "letter",
    intro: "none",
    clickKick: false,
    guides: false,
    sweep: true,
    draggable: !narrow,
    labels: !narrow,
    specks: 14,
    reach: 170,
    strokeWidth: 2.2,
    color: "currentColor",
    accentColor: "#a33a2f",
  };

  return (
    <>
      <section className="home-hero">
        <div>
          <h1 className="home-title">
            <span className="visually-hidden">A second look at your skin.</span>
            {LINES.map((line, index) => (
              <span
                key={line}
                className={`tech-line tech-line-${index + 1}`}
                aria-hidden="true"
              >
                <TechText text={line} {...props} />
              </span>
            ))}
          </h1>
          <p>
            Photograph a spot. Our model returns a risk level, a heatmap of what it looked at, and
            plain next steps. It is not a diagnosis.
          </p>
          <div className="home-cta">
            <a className="btn" href="/scan">
              Start a scan
            </a>
            <a className="find" href="/clinics">
              Find a dermatologist &rarr;
            </a>
          </div>
        </div>
        <img src={homeArm} width="598" height="325" alt="Arm with a skin spot marked" />
      </section>
      <section className="steps">
        <div data-reveal>
          <b>01</b>Photograph
        </div>
        <div data-reveal>
          <b>02</b>Add age and body site (optional)
        </div>
        <div data-reveal>
          <b>03</b>Read the result
        </div>
      </section>
      <section className="gives">
        <h2>What a scan gives you</h2>
        <div className="gives-3">
          <div>
            <h3>Risk level</h3>
            <p>A band, not a verdict: looks benign, keep an eye on it, or see a doctor soon.</p>
          </div>
          <div>
            <h3>The heatmap</h3>
            <p>The part of the photo the model actually looked at, marked on your own image.</p>
          </div>
          <div>
            <h3>Next steps</h3>
            <p>What to do next in plain words, and when a dermatologist is the right call.</p>
          </div>
        </div>
      </section>
    </>
  );
}
