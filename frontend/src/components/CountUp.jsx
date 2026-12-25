// Count Up: a number counts from zero to its value the first time it comes
// into view. The digits on screen are the real text, so the line still reads
// the same to a screen reader and to a copy-paste; the count is decoration on
// top of it.
//
// It ends on the value itself in every case that is not a visible count:
// reduced motion, a browser without IntersectionObserver, or a number that
// never comes into view. Nothing here is allowed to leave a wrong number on
// the page.
import { useEffect, useRef, useState } from "react";

const REDUCED =
  typeof window.matchMedia === "function" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

// Long enough to read as a count, short enough that the value is not withheld.
const DURATION = 1100;

// Fast at the start, settled at the end: the eye lands on the final digits
// instead of watching the motion.
function easeOut(t) {
  return 1 - Math.pow(1 - t, 3);
}

// Whole numbers get thousands separators ("1,975"); decimals keep their one
// place ("62.3") so the column does not change width while it counts.
function format(value, decimals) {
  if (decimals > 0) return value.toFixed(decimals);
  return Math.round(value).toLocaleString("en-US");
}

export default function CountUp({ value, decimals = 0, suffix = "", duration = DURATION }) {
  const ref = useRef(null);
  const [shown, setShown] = useState(() => (REDUCED ? value : 0));

  useEffect(() => {
    if (REDUCED) return undefined;
    const node = ref.current;
    if (!node || typeof IntersectionObserver !== "function") {
      setShown(value);
      return undefined;
    }
    let frame = 0;
    let started = false;
    const run = () => {
      const start = performance.now();
      const tick = (now) => {
        const progress = Math.min(1, (now - start) / duration);
        if (progress < 1) {
          setShown(value * easeOut(progress));
          frame = requestAnimationFrame(tick);
        } else {
          setShown(value);
        }
      };
      frame = requestAnimationFrame(tick);
    };
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (!entry.isIntersecting || started) return;
          started = true;
          observer.disconnect();
          run();
        });
      },
      { threshold: 0.5 }
    );
    observer.observe(node);
    return () => {
      observer.disconnect();
      if (frame) cancelAnimationFrame(frame);
    };
  }, [value, duration]);

  return (
    <span className="countup" ref={ref}>
      {format(shown, decimals)}
      {suffix}
    </span>
  );
}
