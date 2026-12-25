import { useEffect, useState } from "react";
import { clinicalSummary, heatmap as fetchHeatmap, photoDataUrl, report } from "../api.js";
import { getScan } from "../state.js";
import CountUp from "../components/CountUp.jsx";
import {
  ABSTAIN,
  CLASS_PLAIN,
  CONFIDENCE_NOTE,
  TIER,
  surety,
  topClasses,
} from "../ui.js";
import ScrambledText from "../components/reactbits/ScrambledText.jsx";

// The scramble runs once on mount; with reduced motion the verdict is plain text.
const REDUCED =
  typeof window.matchMedia === "function" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

export default function Result({ navigate }) {
  const [scan] = useState(() => getScan());
  const [status, setStatus] = useState({ text: "", kind: "" });
  const [downloading, setDownloading] = useState(false);
  const [heatmapB64, setHeatmapB64] = useState(
    () => (scan && scan.result && scan.result.heatmap_b64) || null
  );
  const [heatmapPending, setHeatmapPending] = useState(false);
  const [aiSummary, setAiSummary] = useState(
    () => (scan && scan.result && scan.result.llm_explanation) || null
  );

  // A result only exists after a scan, so a cold visit goes back to the start.
  useEffect(() => {
    if (!scan) navigate("/scan", { replace: true, force: true });
  }, [scan, navigate]);

  if (!scan) return null;

  const result = scan.result || {};
  // An abstention is not a prediction. The page says so in the same words the
  // report uses, instead of naming a class the model did not stand behind.
  const abstained = result.is_actionable === false;
  const tier = abstained ? ABSTAIN : TIER[result.risk_level] || TIER.yellow;
  const plain = CLASS_PLAIN[result.predicted_class] || result.class_name || "this lesion";
  // An abstention has no class to show, so the breakdown stays hidden there:
  // listing classes would name a lesion the model refused to name.
  const rows = abstained ? [] : topClasses(result, 3);
  // Owner decision 2026-12-25: the side panel shows the AI summary only,
  // not the deterministic meaning lines above it. The backend returns a
  // plain-language static note when Groq is unavailable, so this panel
  // is never empty once the fetch settles; abstentions carry their
  // guidance text in llm_explanation already.
  const [summaryFailed, setSummaryFailed] = useState(false);
  const [summaryAttempt, setSummaryAttempt] = useState(0);
  // Only an inline image the API generated belongs in this <img>; anything
  // else (an external URL, a script scheme) is dropped, not rendered.
  const heatmap =
    typeof heatmapB64 === "string" && heatmapB64.startsWith("data:image/")
      ? heatmapB64
      : null;

  // The prediction arrived without a heatmap so the result could show
  // first (occlusion is most of the scan time). Fetch the overlay now;
  // if it fails, the result stands without it.
  useEffect(() => {
    if (!scan || heatmapB64 || !scan.file || !result.predicted_class) return;
    let alive = true;
    setHeatmapPending(true);
    fetchHeatmap(scan.file, scan.options, result.predicted_class)
      .then((b64) => {
        if (alive && b64) setHeatmapB64(b64);
      })
      .catch(() => {})
      .finally(() => {
        if (alive) setHeatmapPending(false);
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Groq note in the background: the deterministic side summary is
  // already on screen, this adds plain-language prose when it arrives
  // and is reused verbatim in the PDF. Failure just leaves the side
  // summary standing alone. Abstentions keep their guidance text.
  useEffect(() => {
    if (!scan || aiSummary || result.is_actionable === false) return undefined;
    let alive = true;
    clinicalSummary(result, scan.options)
      .then((summary) => {
        if (!alive) return;
        if (summary) setAiSummary(summary);
        else setSummaryFailed(true);
      })
      .catch(() => {
        if (alive) setSummaryFailed(true);
      })
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [summaryAttempt]);

  async function downloadPdf(event) {
    event.preventDefault();
    if (downloading) return;
    setDownloading(true);
    setStatus({ text: "Preparing the report…", kind: "busy" });
    try {
      // The summary is generated here, at download time, instead of
      // blocking every scan on it. An abstention already carries its
      // guidance text from /predict; a failed summary just omits the
      // section, as before.
      let reportResult = {
        ...result,
        heatmap_b64: heatmapB64 || result.heatmap_b64,
        patient_context: scan.options
          ? {
              age: scan.options.age || null,
              sex: scan.options.sex || null,
              site: scan.options.site || null,
              familyHistory: scan.options.familyHistory ?? null,
            }
          : null,
      };
      if (!reportResult.llm_explanation && aiSummary) {
        reportResult = { ...reportResult, llm_explanation: aiSummary };
      } else if (!reportResult.llm_explanation && result.is_actionable !== false) {
        const summary = await clinicalSummary(result, scan.options).catch(() => null);
        if (summary) reportResult = { ...reportResult, llm_explanation: summary };
      }
      const body = await report(reportResult, await photoDataUrl(scan.photo));
      if (!body || typeof body.pdf_b64 !== "string" || !body.pdf_b64) {
        throw new Error("The report could not be created.");
      }
      const bytes = atob(body.pdf_b64);
      const buffer = new Uint8Array(bytes.length);
      for (let i = 0; i < bytes.length; i += 1) buffer[i] = bytes.charCodeAt(i);
      const url = URL.createObjectURL(new Blob([buffer], { type: "application/pdf" }));
      const link = document.createElement("a");
      link.href = url;
      link.download = "dermassist-report.pdf";
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      setStatus({ text: "Report downloaded.", kind: "ok" });
    } catch (err) {
      setStatus({ text: err.message || "The report could not be created.", kind: "err" });
    } finally {
      setDownloading(false);
    }
  }

  return (
    <>
      <p className="eyebrow">YOUR RESULT</p>
      <div className="result-head">
        <span className="swatch" id="tier-swatch" style={{ background: tier.swatch }}></span>
        <h1 id="tier-heading">
          {REDUCED ? (
            tier.heading
          ) : (
            <ScrambledText
              className="result-verdict"
              radius={0}
              clickBurst={false}
              duration={1}
              scrambleChars=".:"
            >
              {tier.heading}
            </ScrambledText>
          )}
        </h1>
      </div>
      <p className="result-sub" id="result-sub">
        {abstained ? ABSTAIN.sub : `Most likely: ${plain}. ${surety(result.confidence || 0)}`}
      </p>
      {rows.length > 0 && (
        <div className="probs" id="probs">
          <p className="probs-head">How the model split its answer</p>
          <ul className="prob-list" id="prob-list">
            {rows.map((row) => (
              <li className="prob" key={row.code}>
                <span className="prob-name">{row.name}</span>
                <span className="prob-bar">
                  <i style={{ width: `${Math.max(0, Math.min(100, row.pct)).toFixed(1)}%` }}></i>
                </span>
                <span className="prob-pct">
                  <CountUp value={row.pct} decimals={1} suffix="%" />
                </span>
              </li>
            ))}
          </ul>
          <p className="probs-note">{CONFIDENCE_NOTE}</p>
        </div>
      )}
      <section className="result-grid">
        <div>
          {scan.photo && <img id="result-photo" src={scan.photo} alt="The photo you submitted" />}
          <p className="cap">Your photo</p>
        </div>
        <div>
          {heatmap && <img id="result-heat" src={heatmap} alt="Heatmap of where the AI looked" />}
          <p className="cap">{heatmapPending && !heatmap ? "Preparing heatmap…" : "Where the AI looked"}</p>
        </div>
        <div className="meaning" id="meaning">
          <h3 data-reveal>What this means</h3>
          {aiSummary ? (
            <p className="ai-summary" data-reveal>
              {aiSummary}
            </p>
          ) : summaryFailed ? (
            <>
              <p className="ai-summary" data-reveal>
                {abstained
                  ? ABSTAIN.meaning.join(" ")
                  : "The summary could not be loaded. The result above still stands: have this lesion examined in person, especially if it changes, bleeds or does not heal."}
              </p>
              {!abstained && (
                <button
                  className="btn light"
                  type="button"
                  onClick={() => {
                    setSummaryFailed(false);
                    setSummaryAttempt((n) => n + 1);
                  }}
                >
                  Try summary again
                </button>
              )}
            </>
          ) : (
            <p className="ai-summary ai-summary-pending" aria-live="polite">
              Writing a plain-language summary…
            </p>
          )}
        </div>
      </section>
      <div className="result-btns">
        <a className="btn" href="/clinics">
          Find a dermatologist
        </a>
        <button className="btn light" type="button" disabled={downloading} onClick={downloadPdf}>
          Download report (PDF)
        </button>
        <a className="newscan" href="/scan">
          New scan &rarr;
        </a>
      </div>
      <p
        className={`status${status.kind ? " " + status.kind : ""}${status.text ? "" : " hidden"}`}
        role="status"
        aria-live="polite"
      >
        {status.text}
      </p>
    </>
  );
}
