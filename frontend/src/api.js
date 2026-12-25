// Client for the DermAssist backend.
//
// Every call throws an ApiError whose message is already written for a patient,
// so page code can show err.message directly.
import { API_BASE_URL } from "./config.js";

const BASE = (API_BASE_URL || "").replace(/\/+$/, "");

export class ApiError extends Error {
  constructor(message, status = 0, code = "") {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

// A request that never reaches the server throws a bare TypeError ("Failed to
// fetch"), which is a browser message, not something to show a patient. Turn it
// into the same kind of ApiError every other failure produces. An abort keeps
// its own identity so the scan view can print its own wording. Every call also
// gets a deadline: a hung upstream must surface as an error the page can show,
// not a skeleton that spins forever. A caller-supplied signal (the scan view's
// own give-up timer, a superseded clinic search) still wins.
async function request(url, init, timeoutMs) {
  const controller = new AbortController();
  const callerSignal = init && init.signal;
  const onCallerAbort = () => controller.abort();
  if (callerSignal) {
    if (callerSignal.aborted) controller.abort();
    else callerSignal.addEventListener("abort", onCallerAbort, { once: true });
  }
  let timedOut = false;
  const timer = timeoutMs
    ? setTimeout(() => {
        timedOut = true;
        controller.abort();
      }, timeoutMs)
    : null;
  try {
    return await fetch(url, { ...init, signal: controller.signal });
  } catch (err) {
    if (timedOut) {
      throw new ApiError(
        "That took too long. Check your connection and try again.",
        0,
        "timeout"
      );
    }
    if (err && err.name === "AbortError") throw err;
    throw new ApiError(
      "Could not reach the server. Check your connection and try again.",
      0,
      "network"
    );
  } finally {
    if (timer) clearTimeout(timer);
    if (callerSignal) callerSignal.removeEventListener("abort", onCallerAbort);
  }
}

function assertConfigured() {
  if (!BASE) {
    throw new ApiError(
      "The site is not connected to its backend yet. Please try again later.",
      0,
      "not_configured"
    );
  }
}

// The design offers Arm and Leg; the model was trained on the clinical names.
const SITE_MAP = {
  arm: "upper extremity",
  leg: "lower extremity",
  face: "face",
  back: "back",
  chest: "chest",
};

export function mapSite(label) {
  if (!label) return "";
  return SITE_MAP[String(label).trim().toLowerCase()] || "";
}

async function readError(response) {
  try {
    const body = await response.json();
    const detail = body && body.detail;
    if (detail && typeof detail === "object" && detail.message) {
      return { message: detail.message, code: detail.code || "" };
    }
    if (typeof detail === "string") return { message: detail, code: "" };
  } catch {
    // Body was not JSON; fall through to the status-based message.
  }
  return { message: "", code: "" };
}

function friendlyError(response, fallback) {
  if (response.status === 429) {
    return new ApiError(
      "Too many scans from this connection. Wait a minute and try again.",
      429,
      "rate_limited"
    );
  }
  if (response.status === 422) {
    return new ApiError(
      "That photo could not be analysed. Use good light, keep the spot in focus and fill most of the frame, then try again.",
      422,
      "quality"
    );
  }
  if (response.status === 413) {
    return new ApiError(
      "That photo is too large. Please use a smaller one.",
      413,
      "too_large"
    );
  }
  if (response.status === 503) {
    return new ApiError(
      "The service is busy right now. Please try again in a minute.",
      503,
      "busy"
    );
  }
  return new ApiError(
    fallback || "Something went wrong. Please try again.",
    response.status
  );
}

// Shrinks a large photo in the browser so it fits the upload limit.
export function downscale(file, maxSide = 1600, quality = 0.9) {
  if (typeof createImageBitmap !== "function") return Promise.resolve(file);
  return createImageBitmap(file, { imageOrientation: "from-image" })
    .then((bitmap) => {
      const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(bitmap.width * scale);
      canvas.height = Math.round(bitmap.height * scale);
      canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      return new Promise((resolve) => {
        canvas.toBlob(
          (blob) =>
            resolve(blob ? new File([blob], "scan.jpg", { type: "image/jpeg" }) : file),
          "image/jpeg",
          quality
        );
      });
    })
    .catch(() => file);
}

function scanForm(file, options) {
  const form = new FormData();
  form.append("file", file);
  if (options.age) form.append("age", String(options.age));
  if (options.sex) form.append("sex", options.sex);
  const site = mapSite(options.site);
  if (site) form.append("anatomical_site", site);
  if (options.familyHistory === true) form.append("history_of_melanoma", "true");
  return form;
}

export async function predict(file, options = {}, signal) {
  assertConfigured();

  const form = scanForm(file, options);

  // Heatmap inline with the result (owner decision 2026-12-25: result
  // and heatmap together, even though occlusion is most of the scan
  // time). The Groq summary still does not block the scan: it only
  // prints in the PDF report, so it is generated at download time.
  const response = await request(
    BASE + "/predict?generate_summary=false&save_to_cloud=true",
    { method: "POST", body: form, signal }
  );
  if (!response.ok) {
    const err = await readError(response);
    throw friendlyError(response, err.message);
  }
  return response.json();
}

// Turns the scan preview into a small JPEG data URL for the PDF report. The
// report embeds a 180 px thumbnail, so anything larger only makes the upload
// heavier. Resolves to null when the photo cannot be read: a report without a
// photo is still worth generating.
export function photoDataUrl(src, maxSide = 720, quality = 0.82) {
  if (!src) return Promise.resolve(null);
  if (typeof createImageBitmap !== "function") return Promise.resolve(null);
  return fetch(src)
    .then((response) => response.blob())
    .then((blob) => createImageBitmap(blob, { imageOrientation: "from-image" }))
    .then((bitmap) => {
      const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(bitmap.width * scale));
      canvas.height = Math.max(1, Math.round(bitmap.height * scale));
      canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      return canvas.toDataURL("image/jpeg", quality);
    })
    .catch(() => null);
}

export async function report(prediction, photo) {
  assertConfigured();
  const response = await request(
    BASE + "/report",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prediction, history: [], image_b64: photo || null }),
    },
    30000
  );
  if (!response.ok) {
    const err = await readError(response);
    throw friendlyError(response, err.message || "The report could not be created.");
  }
  return response.json();
}

export async function geocode(query, signal) {
  assertConfigured();
  const response = await request(
    BASE + "/geocode?q=" + encodeURIComponent(query),
    { signal },
    20000
  );
  if (!response.ok) {
    let body = null;
    try {
      body = await response.json();
    } catch {
      body = null;
    }
    const fallback =
      response.status === 404 ? "Could not find that place." : "The place lookup is unavailable right now.";
    throw new ApiError((body && body.detail) || fallback, response.status);
  }
  return response.json();
}

// Name the place a search is centred on. It is a label, never a gate: a failed
// lookup returns null so the page still shows the clinics it found.
export async function reverseGeocode(lat, lon, signal) {
  if (!BASE) return null;
  const response = await request(
    BASE + "/reverse-geocode?lat=" + encodeURIComponent(lat) + "&lon=" + encodeURIComponent(lon),
    { signal },
    12000
  );
  if (!response.ok) return null;
  try {
    return await response.json();
  } catch {
    return null;
  }
}

export async function clinics(lat, lon, radiusKm, signal) {
  assertConfigured();
  let query = "?lat=" + encodeURIComponent(lat) + "&lon=" + encodeURIComponent(lon);
  if (radiusKm) query += "&radius_km=" + encodeURIComponent(radiusKm);
  // The backend function itself is capped at 60 s and a clinic search can
  // legitimately use much of that across its map tiers, so the deadline sits
  // just past it: the server's own answer (or its 503) should win the race.
  const response = await request(BASE + "/clinics" + query, { signal }, 65000);
  if (!response.ok) {
    // A map outage comes back as 503 with the reason in the body. Read it, so the
    // page can say "busy" or "broken" instead of a generic failure.
    let body = null;
    try {
      body = await response.json();
    } catch {
      body = null;
    }
    if (body && body.message) {
      const error = new ApiError(body.message, response.status, body.reason || "");
      error.reason = body.reason || "";
      throw error;
    }
    throw friendlyError(response, "Could not find clinics near you.");
  }
  return response.json();
}


// The occlusion heatmap for a prediction already on screen. Failure is
// cosmetic — the caller keeps the result and just omits the overlay.
export async function heatmap(file, options, targetClass) {
  assertConfigured();
  const form = scanForm(file, options || {});
  form.append("target_class", targetClass);
  const response = await request(
    BASE + "/heatmap",
    { method: "POST", body: form },
    90000
  );
  if (!response.ok) {
    const err = await readError(response);
    throw friendlyError(response, err.message || "The heatmap could not be created.");
  }
  const body = await response.json();
  return typeof body.heatmap_b64 === "string" ? body.heatmap_b64 : null;
}

// Groq educational summary. Fetched in the background once the result is
// on screen (and reused for the PDF), so it never blocks the scan itself.
export async function clinicalSummary(result, options) {
  assertConfigured();
  const opts = options || {};
  const ranked = [...(result.probabilities || [])].sort(
    (a, b) => Number(b.probability) - Number(a.probability)
  );
  const runnerUp = ranked.find((p) => p.class_code !== result.predicted_class);
  const response = await request(
    BASE + "/clinical-summary",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        top_class: result.predicted_class,
        top_name: result.class_name,
        // Class-level risk from the prediction itself, not the display
        // tier: the summary prompt treats them as different facts.
        risk_level:
          (result.probabilities || []).find((p) => p.class_code === result.predicted_class)
            ?.risk_level || "BENIGN",
        calibrated_confidence: result.confidence,
        uncertainty_score:
          result.uncertainty === "high" ? 0.8 : result.uncertainty === "medium" ? 0.5 : 0.2,
        // The tier the visitor sees. Sending only class-level risk let
        // the note read calmer than the badge (benign class, yellow
        // routing); the backend validates the note against this tier.
        triage_zone: ["green", "yellow", "red"].includes(result.risk_level)
          ? result.risk_level
          : null,
        triage_label: result.risk_label || null,
        runner_up_class: runnerUp ? runnerUp.class_code : null,
        runner_up_name: runnerUp ? runnerUp.class_name : null,
        runner_up_probability: runnerUp ? Number(runnerUp.probability) : null,
        age: opts.age || null,
        sex: opts.sex || null,
        anatomical_site: mapSite(opts.site) || null,
        history_of_melanoma:
          opts.familyHistory === true ? true : opts.familyHistory === false ? false : null,
      }),
    },
    30000
  );
  if (!response.ok) return null;
  const body = await response.json();
  return typeof body.clinical_summary === "string" ? body.clinical_summary : null;
}


// Fire-and-forget backend wake-up. The scan page calls this on mount so
// the serverless function and model load overlap the visitor choosing a
// photo, instead of stacking onto the prediction itself.
export function warmup() {
  if (!BASE) return;
  fetch(BASE + "/health").catch(() => {});
}
