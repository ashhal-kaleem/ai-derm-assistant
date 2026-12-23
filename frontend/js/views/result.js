// Result: render the prediction the scan view handed over.
import { photoDataUrl, report } from "../api.js";
import { getScan } from "../state.js";
import { navigate } from "../router.js";
import {
  ABSTAIN, CLASS_MEANING, CLASS_PLAIN, CONFIDENCE_NOTE, TIER, setStatus, surety, topClasses,
} from "../ui.js";

export const className = "";

export function render(root) {
  const scan = getScan();

  // A result only exists after a scan, so a cold visit goes back to the start.
  if (!scan) {
    navigate("/scan", { replace: true, force: true });
    return;
  }

  const result = scan.result || {};
  // An abstention is not a prediction. The page says so in the same words the
  // report uses, instead of naming a class the model did not stand behind.
  const abstained = result.is_actionable === false;
  const tier = abstained ? ABSTAIN : TIER[result.risk_level] || TIER.yellow;
  const plain = CLASS_PLAIN[result.predicted_class] || result.class_name || "this lesion";

  root.innerHTML = `
<p class="eyebrow">YOUR RESULT</p>
<div class="result-head"><span class="swatch" id="tier-swatch"></span><h1 id="tier-heading"></h1></div>
<p class="result-sub" id="result-sub"></p>
<div class="probs hidden" id="probs">
  <p class="probs-head">How the model split its answer</p>
  <ul class="prob-list" id="prob-list"></ul>
  <p class="probs-note"></p>
</div>
<section class="result-grid">
  <div><img id="result-photo" class="hidden" alt="The photo you submitted"><p class="cap">Your photo</p></div>
  <div><img id="result-heat" class="hidden" alt="Heatmap of where the AI looked"><p class="cap">Where the AI looked</p></div>
  <div class="meaning" id="meaning"></div>
</section>
<div class="result-btns">
  <a class="btn" href="/clinics">Find a dermatologist</a>
  <button class="btn light" id="download-pdf" type="button">Download report (PDF)</button>
  <a class="newscan" href="/scan">New scan &rarr;</a>
</div>
<p class="status hidden" id="result-status" role="status" aria-live="polite"></p>`;

  root.querySelector("#tier-heading").textContent = tier.heading;
  root.querySelector("#tier-swatch").style.background = tier.swatch;
  root.querySelector("#result-sub").textContent = abstained
    ? ABSTAIN.sub
    : "Most likely: " + plain + ". " + surety(result.confidence || 0);

  // An abstention has no class to show, so the breakdown stays hidden there:
  // listing classes would name a lesion the model refused to name.
  if (!abstained) {
    const rows = topClasses(result, 3);
    if (rows.length) {
      const list = root.querySelector("#prob-list");
      rows.forEach((row) => {
        const li = document.createElement("li");
        li.className = "prob";
        const name = document.createElement("span");
        name.className = "prob-name";
        name.textContent = row.name;
        const bar = document.createElement("span");
        bar.className = "prob-bar";
        const fill = document.createElement("i");
        fill.style.width = Math.max(0, Math.min(100, row.pct)).toFixed(1) + "%";
        bar.appendChild(fill);
        const pct = document.createElement("span");
        pct.className = "prob-pct";
        pct.textContent = row.pct.toFixed(1) + "%";
        li.append(name, bar, pct);
        list.appendChild(li);
      });
      root.querySelector("#probs .probs-note").textContent = CONFIDENCE_NOTE;
      root.querySelector("#probs").classList.remove("hidden");
    }
  }

  if (scan.photo) {
    const photo = root.querySelector("#result-photo");
    photo.src = scan.photo;
    photo.classList.remove("hidden");
  }

  if (result.heatmap_b64) {
    const heat = root.querySelector("#result-heat");
    heat.src = result.heatmap_b64;
    heat.classList.remove("hidden");
  }

  const meaning = root.querySelector("#meaning");
  const heading = document.createElement("h3");
  heading.textContent = "What this means";
  heading.setAttribute("data-reveal", "");
  meaning.appendChild(heading);
  const lines = abstained
    ? ABSTAIN.meaning
    : CLASS_MEANING[result.predicted_class] || [
        "The model could not describe this lesion in plain terms.",
        "A dermatologist should look at it.",
      ];
  lines.forEach((line) => {
    const p = document.createElement("p");
    p.textContent = line;
    p.setAttribute("data-reveal", "");
    meaning.appendChild(p);
  });

  const statusEl = root.querySelector("#result-status");

  root.querySelector("#download-pdf").addEventListener("click", async (event) => {
    event.preventDefault();
    setStatus(statusEl, "Preparing the report…", "busy");
    try {
      const body = await report(result, await photoDataUrl(scan.photo));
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
      setStatus(statusEl, "Report downloaded.", "ok");
    } catch (err) {
      setStatus(statusEl, err.message || "The report could not be created.", "err");
    }
  });
}
