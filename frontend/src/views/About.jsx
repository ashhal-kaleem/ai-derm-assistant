import CountUp from "../components/CountUp.jsx";
import SplitText from "../components/SplitText.jsx";

// Word blur: the heading generates word by word. Each word starts blurred and
// transparent and settles in on a stagger; the animation itself lives in
// css/motion.css. The spaces between words stay real text nodes, not margins,
// so the heading still reads as a sentence to a screen reader and copy-paste.
function WordBlur({ lines }) {
  let index = 0;
  return lines.map((line, lineIndex) => (
    <span className="gen-line" key={lineIndex}>
      {line.split(" ").map((word, wordIndex) => (
        <span key={wordIndex}>
          {wordIndex > 0 ? " " : null}
          <span className="gen-word" style={{ "--i": index++ }}>
            {word}
          </span>
        </span>
      ))}
      {lineIndex < lines.length - 1 ? " " : null}
    </span>
  ));
}

export default function About() {
  return (
    <>
      <section className="about-hero" data-reveal>
        <h1>
          <WordBlur lines={["How DermAssist works."]} />
        </h1>
        <p>
          You take a photo of a skin spot. The AI compares it with thousands of checked skin images
          and tells you how worried to be, and shows where it looked.
        </p>
      </section>
      <section className="about-cols">
        <div data-reveal>
          <SplitText lines={["What it can spot"]} />
          <ul className="spot">
            <li>
              <i className="red"></i>Melanoma
            </li>
            <li>
              <i className="red"></i>Basal cell carcinoma
            </li>
            <li>
              <i className="orange"></i>Actinic keratosis
            </li>
            <li>
              <i className="olive"></i>Seborrheic keratosis
            </li>
            <li>
              <i className="olive"></i>Mole
            </li>
            <li>
              <i className="olive"></i>Dermatofibroma
            </li>
            <li>
              <i className="olive"></i>Blood vessel spot
            </li>
          </ul>
          <ul className="spot legend">
            <li>
              <i className="olive"></i>Looks benign
            </li>
            <li>
              <i className="orange"></i>Keep an eye on it
            </li>
            <li>
              <i className="red"></i>See a doctor soon
            </li>
          </ul>
        </div>
        <div data-reveal>
          <SplitText lines={["How well it works"]} />
          <p className="big">
            Caught <CountUp value={85} /> of every
            <br />
            100 melanomas
          </p>
          <p className="test">
            in a test on <CountUp value={1975} /> photos it had never seen.
          </p>
          <div className="disclaimer">
            DermAssist is not a doctor. It can be wrong.
            <br />
            If a spot worries you, see a dermatologist.
          </div>
        </div>
        <div className="privacy" data-reveal>
          <SplitText lines={["Your privacy"]} />
          <p>No account needed. Your photo is stored securely and used only to give you this result.</p>
        </div>
      </section>
    </>
  );
}
