import { useEffect, useState } from "react";
import { photoDataUrl, report } from "../api.js";
import { getScan } from "../state.js";
import {
  ABSTAIN,
  CLASS_MEANING,
  CLASS_PLAIN,
  CONFIDENCE_NOTE,
  TIER,
  surety,
  topClasses,
} from "../ui.js";

export default function Result({ navigate }) {
  const [scan] = useState(() => getScan());
  const [status, setStatus] = useState({ text: "", kind: "" });
  const [downloading, setDownloading] = useState(false);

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
  const lines = abstained
    ? ABSTAIN.meaning
    : CLASS_MEANING[result.predicted_class] || [
        "The model could not describe this lesion in plain terms.",
        "A dermatologist should look at it.",
      ];
  // Only an inline image the API generated belongs in this <img>; anything
  // else (an external URL, a script scheme) is dropped, not rendered.
  const heatmap =
    typeof result.heatmap_b64 === "string" && result.heatmap_b64.startsWith("data:image/")
      ? result.heatmap_b64
      : null;

  async function downloadPdf(event) {
    event.preventDefault();
    if (downloading) return;
    setDownloading(true);
    setStatus({ text: "Preparing the report…", kind: "busy" });
    try {
      const body = await report(result, await photoDataUrl(scan.photo));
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
        <h1 id="tier-heading">{tier.heading}</h1>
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
                <span className="prob-pct">{row.pct.toFixed(1)}%</span>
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
          <p className="cap">Where the AI looked</p>
        </div>
        <div className="meaning" id="meaning">
          <h3 data-reveal>What this means</h3>
          {lines.map((line) => (
            <p key={line} data-reveal>
              {line}
            </p>
          ))}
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
