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
// its own identity so the scan view can print its own wording.
async function request(url, init) {
  try {
    return await fetch(url, init);
  } catch (err) {
    if (err && err.name === "AbortError") throw err;
    throw new ApiError(
      "Could not reach the server. Check your connection and try again.",
      0,
      "network"
    );
  }
}

function assertConfigured() {
  if (!BASE || BASE.indexOf("__API_BASE_URL__") !== -1) {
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
  } catch (err) {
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

export async function predict(file, options = {}, signal) {
  assertConfigured();

  const form = new FormData();
  form.append("file", file);
  form.append("save_to_cloud", "true");
  if (options.age) form.append("age", String(options.age));
  if (options.sex) form.append("sex", options.sex);
  const site = mapSite(options.site);
  if (site) form.append("anatomical_site", site);
  if (options.familyHistory === true) form.append("history_of_melanoma", "true");

  const response = await request(BASE + "/predict", { method: "POST", body: form, signal });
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
  const response = await request(BASE + "/report", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ prediction, history: [], image_b64: photo || null }),
  });
  if (!response.ok) {
    const err = await readError(response);
    throw friendlyError(response, err.message || "The report could not be created.");
  }
  return response.json();
}

export async function geocode(query) {
  assertConfigured();
  const response = await request(BASE + "/geocode?q=" + encodeURIComponent(query));
  if (!response.ok) {
    let body = null;
    try {
      body = await response.json();
    } catch (err) {
      body = null;
    }
    const fallback =
      response.status === 404 ? "Could not find that place." : "The place lookup is unavailable right now.";
    throw new ApiError((body && body.detail) || fallback, response.status);
  }
  return response.json();
}

export async function clinics(lat, lon, radiusKm) {
  assertConfigured();
  let query = "?lat=" + encodeURIComponent(lat) + "&lon=" + encodeURIComponent(lon);
  if (radiusKm) query += "&radius_km=" + encodeURIComponent(radiusKm);
  const response = await request(BASE + "/clinics" + query);
  if (!response.ok) {
    // A map outage comes back as 503 with the reason in the body. Read it, so the
    // page can say "busy" or "broken" instead of a generic failure.
    let body = null;
    try {
      body = await response.json();
    } catch (err) {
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
