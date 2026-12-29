import { useEffect, useRef, useState } from "react";
import TechText from "../components/TechText.jsx";
import SplitText from "../components/SplitText.jsx";
import RotatingText from "../components/reactbits/RotatingText.jsx";
import VenomButton from "../components/reactbits/VenomButton.tsx";
import homeArm from "../../assets/home-arm.jpg";

// The heading is drawn on a canvas by React Bits' TechText (components/TechText.jsx):
// solid serif type that turns each letter into its dashed outline under the
// pointer, with a measurement frame and size label. The real words stay in a
// visually-hidden span inside the h1, so the heading is still selectable text and
// reads as one sentence to a screen reader; the canvases are decoration and are
// hidden from the accessibility tree.
const NARROW = "(max-width: 700px)";

// reactbits' RotatingText cycles the word itself; with reduced motion the line
// is plain text so nothing moves.
const REDUCED =
  typeof window.matchMedia === "function" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const ROTATE = ["mole", "spot", "rash", "patch"];

const LINES = ["A second look", "at your skin."];

// The hero's primary action is a Venom button (components/reactbits/VenomButton.tsx):
// the button itself is transparent slime drawn on a full-viewport canvas, and a
// click floods the whole screen. The route changes only once the ooze has covered
// the viewport: the engine reports "flooded" after 2.0s of flood time (3.2s at the
// latest), so 3000ms is the first delay that lets the screen fill before the page
// swaps. The secondary action is a plain link in the same button box - it carries
// no venom.
const FLOOD_MS = 3000;

export default function Home({ navigate }) {
  const narrow = window.matchMedia(NARROW).matches;
  const floodTimer = useRef(0);
  // The hero's text column paints above the slime canvas, so tendrils pass behind
  // the words instead of over them. While the flood runs it drops below the
  // canvas again, or the ooze would wash across a screen of text that stays put.
  const [flooding, setFlooding] = useState(false);

  // A flood in progress owns the click: a second tap must not queue a second
  // navigation, and leaving the page clears the pending one.
  useEffect(() => () => clearTimeout(floodTimer.current), []);
  const floodTo = (path) => {
    if (floodTimer.current) return;
    floodTimer.current = setTimeout(() => navigate(path), FLOOD_MS);
  };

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
        <div className={flooding ? "home-hero-text flood-under" : "home-hero-text"}>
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
          <p className="hero-rotate">
            Check a{" "}
            {REDUCED ? (
              ROTATE[0]
            ) : (
              <RotatingText
                texts={ROTATE}
                mainClassName="hero-rotate-word"
                rotationInterval={2000}
                splitBy="characters"
                staggerDuration={0.015}
                initial={{ y: "100%", opacity: 0 }}
                animate={{ y: 0, opacity: 1 }}
                exit={{ y: "-120%", opacity: 0 }}
                transition={{ type: "spring", damping: 30, stiffness: 400 }}
              />
            )}
          </p>
          <p>
            Photograph a spot. Our model returns a risk level, a heatmap of what it looked at, and
            plain next steps. It is not a diagnosis.
          </p>
          <div className="home-cta">
            <VenomButton
              className="venom-cta venom-cta-primary"
              zIndex={1}
              onClick={() => floodTo("/scan")}
              onFloodChange={(state) => setFlooding(state !== "idle")}
            >
              Start a scan
            </VenomButton>
            <a className="btn venom-pair" href="/clinics">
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
      <section className="gives" data-reveal>
        <SplitText lines={["What a scan gives you"]} />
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

      <section className="means" data-reveal>
        <SplitText className="sec-h2" lines={["What the result means"]} />
        <p className="sec-lead">Every scan lands in one of three bands. The band is not a diagnosis.</p>
        <div className="means-band" aria-hidden="true">
          <i />
          <i />
          <i />
        </div>
        <div className="means-3">
          <div>
            <h3>
              <span className="means-sw ok" aria-hidden="true" />
              Looks benign
            </h3>
            <p>Nothing in the photo stood out. Keep an eye on it and check again in a few weeks.</p>
          </div>
          <div>
            <h3>
              <span className="means-sw watch" aria-hidden="true" />
              Keep an eye on it
            </h3>
            <p>
              Something is worth watching. Photograph it again in a few weeks, and show a doctor
              if it changes.
            </p>
          </div>
          <div>
            <h3>
              <span className="means-sw soon" aria-hidden="true" />
              See a doctor soon
            </h3>
            <p>The model saw something it cannot call safe. Book a dermatologist rather than waiting.</p>
          </div>
        </div>
      </section>

      <section className="doctor" data-reveal>
        <SplitText className="sec-h2" lines={["When to see a doctor instead"]} />
        <p className="sec-lead">Some spots should not wait for a photo.</p>
        <ul className="doctor-list">
          <li>Bleeding or crusting that does not heal</li>
          <li>Changing shape, colour or size over weeks</li>
          <li>Pain, itch or tenderness in one spot</li>
          <li>A new dark spot, especially after 40</li>
        </ul>
        <p className="doctor-note">
          This tool can be wrong in both directions. If a spot worries you, see a dermatologist
          whether the result is reassuring or not.
        </p>
        <a className="find" href="/clinics">
          Find a dermatologist &rarr;
        </a>
      </section>

      <section className="faq" data-reveal>
        <SplitText className="sec-h2" lines={["Questions people ask"]} />
        <div className="faq-list">
          <div className="faq-item">
            <h3 className="faq-q">Is this a diagnosis?</h3>
            <p className="faq-a">
              No. It gives a risk band and what to do next. A dermatologist diagnoses with a close
              look, and sometimes a biopsy.
            </p>
          </div>
          <div className="faq-item">
            <h3 className="faq-q">What photo works best?</h3>
            <p className="faq-a">
              Good light, in focus, the spot filling most of the frame. A phone photo is fine.
            </p>
          </div>
          <div className="faq-item">
            <h3 className="faq-q">What happens to my photo?</h3>
            <p className="faq-a">
              It is stored securely and used only to give you this result. No account and no name
              are needed.
            </p>
          </div>
        </div>
        <div className="close-cta">
          <SplitText lines={["One photo is enough."]} />
          <a className="btn" href="/scan">
            Start a scan
          </a>
        </div>
      </section>
    </>
  );
}
