// Text and tier mappings shared by the result and scan pages.
//
// Every phrase here avoids the reassuring absolutes the backend validator
// rejects: nothing on this site tells a patient a lesion is harmless.

export const CLASS_PLAIN = {
  nv: "Common mole",
  mel: "Melanoma",
  bcc: "Basal cell carcinoma",
  akiec: "Actinic keratosis",
  bkl: "Seborrheic keratosis",
  df: "Dermatofibroma",
  vasc: "Blood vessel spot",
};

export const CLASS_MEANING = {
  nv: [
    "This looks like a common mole.",
    "Watch it for changes in size, shape or colour.",
    "If it bleeds, itches or changes, see a dermatologist.",
  ],
  mel: [
    "The model's closest match is melanoma, a serious skin cancer.",
    "Do not wait for it to change before acting.",
    "See a dermatologist as soon as possible so it can be examined.",
  ],
  bcc: [
    "This looks like basal cell carcinoma, a slow-growing skin cancer.",
    "It rarely spreads quickly, but it does need treatment.",
    "A dermatologist should confirm it and discuss removal.",
  ],
  akiec: [
    "This looks like actinic keratosis, sun damage that can become skin cancer over time.",
    "It is worth having looked at rather than watched.",
    "A dermatologist should confirm it and discuss treatment.",
  ],
  bkl: [
    "This looks like seborrheic keratosis, a common non-cancerous growth.",
    "It does not usually need treatment unless it catches or bleeds.",
    "A dermatologist should confirm it, especially if it changes.",
  ],
  df: [
    "This looks like a dermatofibroma, a common non-cancerous firm bump.",
    "They usually stay the same for years.",
    "A dermatologist should confirm it if it changes, grows or hurts.",
  ],
  vasc: [
    "This looks like a blood vessel spot, such as a cherry angioma.",
    "These are common and non-cancerous.",
    "A dermatologist should confirm it if it bleeds or grows.",
  ],
};

export const TIER = {
  green: { heading: "Looks benign", swatch: "#4b7f52" },
  yellow: { heading: "Keep an eye on it", swatch: "#b8873b" },
  red: { heading: "See a doctor soon", swatch: "#a33a2f" },
};

// What the result page shows when the model abstains (is_actionable === false).
// It must never show a named class here: the report prints "Inconclusive" and
// the guidance in backend/src/api/routes.py (ABSTENTION_GUIDANCE) for the same
// scan, so the two would contradict each other. Keep this wording in step with
// that constant.
export const ABSTAIN = {
  heading: "Inconclusive",
  swatch: "#b8873b",
  sub: "No lesion type was assigned from this photo.",
  meaning: [
    "Retake the photo in focus, with the lesion filling the frame.",
    "Have any persistent, changing, bleeding or suspicious lesion examined by a dermatologist.",
  ],
};

// One line under every breakdown, on the page and in the report. The number is
// the model's confidence in its own label, not an estimate of disease.
export const CONFIDENCE_NOTE =
  "This is the model's confidence, not the chance of disease.";

// Top classes by probability, plain names, ready for display. Uses the
// per-class probabilities the API returns; the order in all_probs is an
// implementation detail we do not depend on here.
export function topClasses(result, count = 3) {
  const rows = Array.isArray(result.probabilities) ? result.probabilities : [];
  return rows
    .map((p) => ({
      code: p.class_code,
      name: CLASS_PLAIN[p.class_code] || p.class_name || p.class_code,
      pct: Number(p.probability) * 100,
    }))
    .filter((row) => Number.isFinite(row.pct))
    .sort((a, b) => b.pct - a.pct)
    .slice(0, count);
}

export function surety(confidence) {
  if (confidence >= 0.9) return "The AI is very sure.";
  if (confidence >= 0.75) return "The AI is fairly sure.";
  if (confidence >= 0.6) return "The AI is not fully sure.";
  return "The AI is unsure about this one.";
}

export function setStatus(element, text, kind) {
  if (!element) return;
  element.textContent = text || "";
  element.className =
    "status" + (kind ? " " + kind : "") + (text ? "" : " hidden");
}

// The two- and three-way toggles. One choice on at a time.
export function wireSegments(root) {
  (root || document).querySelectorAll(".seg").forEach((group) => {
    group.querySelectorAll("button").forEach((button) => {
      button.addEventListener("click", () => {
        group.querySelectorAll("button").forEach((other) => other.classList.remove("on"));
        button.classList.add("on");
      });
    });
  });
}

export function segmentValue(root, id) {
  const group = (root || document).querySelector("#" + id);
  const on = group && group.querySelector("button.on");
  return on ? on.textContent.trim() : "";
}
