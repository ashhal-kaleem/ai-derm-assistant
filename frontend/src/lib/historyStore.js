// Stores per-user local thumbnails in localStorage (the backend is the source
// of truth for saved lesions across devices via GET /history/lesions).

const KEY_PREFIX = "dermassist.tracked_lesions.v2.";
const DEVICE_KEY = "dermassist.device_id.v1";

function storageKey(userId) {
  return `${KEY_PREFIX}${userId || "anon"}`;
}

export function getDeviceId() {
  try {
    let id = localStorage.getItem(DEVICE_KEY);
    if (!id) {
      id = typeof crypto !== "undefined" && crypto.randomUUID
        ? crypto.randomUUID()
        : `${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
      localStorage.setItem(DEVICE_KEY, id);
    }
    return id;
  } catch {
    return null;
  }
}

export function loadTracked(userId = null) {
  try {
    const raw = localStorage.getItem(storageKey(userId));
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function persist(list, userId = null) {
  try {
    localStorage.setItem(storageKey(userId), JSON.stringify(list));
  } catch {
    // storage full or blocked: history still works from the server, only thumbnails are lost
  }
}

export function trackVisit({ lesion_id, lesion_name, visit_id, thumb, userId = null }) {
  const list = loadTracked(userId);
  const now = new Date().toISOString();
  const existing = list.find((l) => l.lesion_id === lesion_id);
  if (existing) {
    existing.lesion_name = lesion_name;
    existing.thumbs = { ...(existing.thumbs || {}), [visit_id]: thumb };
    existing.updated_at = now;
  } else {
    list.unshift({
      lesion_id,
      lesion_name,
      thumbs: { [visit_id]: thumb },
      updated_at: now,
    });
  }
  persist(list, userId);
}

export function removeTracked(lesion_id, userId = null) {
  persist(loadTracked(userId).filter((l) => l.lesion_id !== lesion_id), userId);
}

// Shrinks a data URL to a small square JPEG so it fits comfortably in localStorage.
export function makeThumb(dataUrl, size = 240) {
  return new Promise((resolve) => {
    if (!dataUrl) return resolve(null);
    const img = new Image();
    img.onload = () => {
      try {
        const canvas = document.createElement("canvas");
        canvas.width = size;
        canvas.height = size;
        const ctx = canvas.getContext("2d");
        const side = Math.min(img.width, img.height);
        const sx = (img.width - side) / 2;
        const sy = (img.height - side) / 2;
        ctx.drawImage(img, sx, sy, side, side, 0, 0, size, size);
        resolve(canvas.toDataURL("image/jpeg", 0.72));
      } catch {
        resolve(null);
      }
    };
    img.onerror = () => resolve(null);
    img.src = dataUrl;
  });
}
