// Scan: pick a photo, optionally add context, send it, hand off the result.
import { predict, downscale } from "../api.js";
import { getScan, setScan } from "../state.js";
import { navigate } from "../router.js";
import { reveal, startProgress } from "../motion.js";
import { segmentValue, setStatus, wireSegments } from "../ui.js";

export const className = "scan-grid";

const MAX_BYTES = 4 * 1024 * 1024;

export function render(root) {
  root.innerHTML = `
<div>
  <h1>Photograph the spot.</h1>
  <p class="scan-sub">Good light, in focus, the spot filling most of the frame.</p>
  <div class="drop" id="drop">
    <span id="drop-placeholder">
      <svg width="130" height="100" viewBox="0 0 130 100" fill="none" stroke="#111" stroke-width="3" aria-hidden="true"><path d="M8 28h24l10-14h46l10 14h24v64H8z" stroke-linejoin="round"/><circle cx="65" cy="60" r="24"/><line x1="108" y1="42" x2="118" y2="42"/></svg>
    </span>
    <img id="preview" class="hidden" alt="The photo you chose">
  </div>
  <input type="file" id="camera-input" accept="image/*" capture="environment" class="hidden">
  <input type="file" id="gallery-input" accept="image/*" class="hidden">
  <div class="scan-btns">
    <button class="btn" id="btn-camera" type="button">Take photo</button>
    <button class="btn light" id="btn-gallery" type="button">Choose from gallery</button>
  </div>
</div>
<div>
  <p class="opt">ABOUT YOU (OPTIONAL)</p>
  <div class="field"><label for="age">Age</label><input type="number" id="age" min="1" max="120" inputmode="numeric" placeholder="Optional"></div>
  <div class="field">
    <label>Sex</label>
    <div class="seg seg3" id="sex"><button class="on" type="button">Male</button><button type="button">Female</button><button type="button">Other</button></div>
  </div>
  <div class="field">
    <label for="site">Where is the spot?</label>
    <select id="site"><option>Select body part</option><option>Arm</option><option>Leg</option><option>Face</option><option>Back</option><option>Chest</option></select>
  </div>
  <div class="field">
    <label>Has anyone in your family had melanoma?</label>
    <div class="seg seg2" id="family"><button class="on" type="button">Yes</button><button type="button">No</button></div>
  </div>
  <p class="note">This is guidance, not a diagnosis. Your photo is stored securely for analysis.</p>
  <button class="btn analyze" id="analyze" type="button" disabled>Analyze</button>
  <p class="status hidden" id="scan-status" role="status" aria-live="polite"></p>
  <div class="progress hidden" id="progress" aria-hidden="true"><span></span></div>
</div>`;

  const drop = root.querySelector("#drop");
  const preview = root.querySelector("#preview");
  const placeholder = root.querySelector("#drop-placeholder");
  const cameraInput = root.querySelector("#camera-input");
  const galleryInput = root.querySelector("#gallery-input");
  const analyzeBtn = root.querySelector("#analyze");
  const statusEl = root.querySelector("#scan-status");
  const progressBar = root.querySelector("#progress");
  const ageInput = root.querySelector("#age");
  const siteSelect = root.querySelector("#site");

  let selected = null;
  let previewUrl = null;

  wireSegments(root);

  function showFile(file) {
    if (!file) return;
    if (!/^image\//.test(file.type)) {
      setStatus(statusEl, "That file is not an image. Choose a photo.", "err");
      return;
    }
    selected = file;
    if (previewUrl && previewUrl !== (getScan() && getScan().photo)) {
      URL.revokeObjectURL(previewUrl);
    }
    previewUrl = URL.createObjectURL(file);
    preview.src = previewUrl;
    preview.classList.remove("hidden");
    if (placeholder) placeholder.classList.add("hidden");
    setStatus(statusEl, "", "");
    analyzeBtn.disabled = false;
    reveal(root);
  }

  root.querySelector("#btn-camera").addEventListener("click", () => cameraInput.click());
  root.querySelector("#btn-gallery").addEventListener("click", () => galleryInput.click());
  [cameraInput, galleryInput].forEach((input) =>
    input.addEventListener("change", () => showFile(input.files && input.files[0]))
  );

  // Dropping a file onto the dashed box is the obvious thing to try.
  ["dragover", "dragenter"].forEach((name) =>
    drop.addEventListener(name, (event) => {
      event.preventDefault();
      drop.classList.add("over");
    })
  );
  ["dragleave", "drop"].forEach((name) =>
    drop.addEventListener(name, (event) => {
      event.preventDefault();
      drop.classList.remove("over");
    })
  );
  drop.addEventListener("drop", (event) =>
    showFile(event.dataTransfer && event.dataTransfer.files[0])
  );

  analyzeBtn.addEventListener("click", async () => {
    if (!selected || analyzeBtn.disabled) return;

    const rawAge = ageInput.value.trim();
    const age = rawAge ? parseInt(rawAge, 10) : null;
    if (rawAge && (isNaN(age) || age < 1 || age > 120)) {
      setStatus(statusEl, "Age must be a number between 1 and 120, or left empty.", "err");
      return;
    }

    analyzeBtn.disabled = true;
    setStatus(statusEl, "Analysing the photo. This usually takes about 15 seconds.", "busy");
    drop.classList.add("analyzing");
    const stopProgress = startProgress(progressBar);

    // A request that never comes back would leave the page saying "Analysing"
    // forever, so give up after 45 s and hand the button back.
    const controller = new AbortController();
    const giveUp = setTimeout(() => controller.abort(), 45000);

    try {
      const file = selected.size > MAX_BYTES ? await downscale(selected) : selected;
      const result = await predict(
        file,
        {
          age,
          sex: segmentValue(root, "sex").toLowerCase(),
          site: siteSelect.value,
          familyHistory: segmentValue(root, "family") === "Yes",
        },
        controller.signal
      );

      setScan({ result, photo: previewUrl });
      navigate("/result");
    } catch (err) {
      stopProgress();
      drop.classList.remove("analyzing");
      analyzeBtn.disabled = false;
      const timedOut = err && err.name === "AbortError";
      setStatus(
        statusEl,
        timedOut ? "The scan took too long. Please try again." : err.message || "Something went wrong.",
        "err"
      );
    } finally {
      clearTimeout(giveUp);
    }
  });

}
