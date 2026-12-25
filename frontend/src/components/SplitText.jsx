// Split Text: a heading's words rise into place, one after another, the first
// time the heading comes into view. Each word sits in its own span, with a real
// space between the spans, so the heading still reads as one sentence to a
// screen reader and to a copy-paste, and it still breaks lines where it did:
// the spans are inline-block, which is what a word already is to the line
// breaker. The rise is a transform, so nothing below the heading moves.
//
// Nothing is armed when the visitor asked for reduced motion or the browser
// cannot report when the heading comes into view: the words are then plain text
// at their final position, and a heading can never be left invisible.
import { useEffect, useRef } from "react";

const REDUCED =
  typeof window.matchMedia === "function" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const CAN_WATCH = typeof IntersectionObserver === "function";

// Each line is a block, so a heading that breaks its lines by hand keeps those
// breaks; a line that wraps on its own still wraps at its spaces.
export default function SplitText({ as: Tag = "h2", className, lines, ...rest }) {
  const ref = useRef(null);
  const armed = !REDUCED && CAN_WATCH;

  useEffect(() => {
    if (!armed) return undefined;
    const node = ref.current;
    if (!node) return undefined;
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (!entry.isIntersecting) return;
          observer.disconnect();
          node.classList.add("in");
        });
      },
      // A third of the heading is enough: it reads as "the heading arrived".
      { threshold: 0.35 }
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [armed]);

  let index = 0;
  return (
    <Tag ref={ref} className={className} data-split={armed ? "true" : undefined} {...rest}>
      {lines.map((line, lineIndex) => (
        <span className="split-line" key={lineIndex}>
          {line.split(" ").map((word, wordIndex) => (
            <span key={wordIndex}>
              {wordIndex > 0 ? " " : null}
              <span className="split-word" style={{ "--i": index++ }}>
                {word}
              </span>
            </span>
          ))}
        </span>
      ))}
    </Tag>
  );
}
