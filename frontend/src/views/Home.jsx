import { useEffect, useRef } from "react";
import { createTechText } from "../effects/tech-text.js";
import homeArm from "../../assets/home-arm.jpg";

// The heading is drawn on a canvas: dashed outline, a lens that fills the glyphs
// under the pointer, specks and a measurement frame. The real words stay in the
// h1 for screen readers and copy-paste; the canvas is decoration.
const HERO_LINES = ["A second look", "at your skin."];
const NARROW = "(max-width: 700px)";

export default function Home() {
  const techRef = useRef(null);

  useEffect(() => {
    const narrow = window.matchMedia(NARROW).matches;
    // Without the destroy, every visit to the home page would leave a frame
    // loop running.
    return createTechText(techRef.current, {
      text: HERO_LINES,
      fontSize: narrow ? 54 : 80,
      strokeWidth: 2.2,
      reach: 170,
      specks: 14,
      labels: !narrow,
      draggable: !narrow,
    });
  }, []);

  return (
    <>
      <section className="home-hero">
        <div>
          <h1 className="home-title">
            <span className="visually-hidden">A second look at your skin.</span>
            <span className="tech-text" ref={techRef} aria-hidden="true"></span>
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
    </>
  );
}
