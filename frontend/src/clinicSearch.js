// Clinic search restored from the 20 December frontend, which found nearby
// clinics reliably: Photon name searches around the visitor first, Overpass
// second, and the DermAssist backend only as the last fallback.
//
// The important differences from the later backend-only search are the
// ranking and radius: dermatology/skin places nearest-first up to 25 km,
// other clinics only within the chosen 10 km, twelve results at most. A
// single 50 km snapshot list made "near me" feel wrong even when the centre
// was right.
import { clinics as backendClinics } from "./api.js";

// kumi.systems and private.coffee are dead mirrors; listing them only made
// the browser wait through failures before reaching the backend snapshot.
const OVERPASS_URLS = [
  "https://overpass-api.de/api/interpreter",
  "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
];
const PHOTON_URL = "https://photon.komoot.io/api/";
const PHOTON_TERMS = ["skin", "derma", "dermatologist", "laser", "cosmetic", "hospital", "clinic"];
const PHOTON_TAGS = ["amenity:hospital", "amenity:clinic", "amenity:doctors", "healthcare"];
const EXCLUDED_VALUES = new Set([
  "dentist",
  "veterinary",
  "pharmacy",
  "parking",
  "optometrist",
  "physiotherapist",
]);
const DERM_STRONG = ["derma", "skin", "cutaneous", "cosmetolog"];
const DERM_WEAK = ["laser", "aesthetic", "cosmetic"];
const NOT_DERM =
  /\b(dental|dentist|dento|ent|eye|hearing|vision|kidney|gyn\w*|children|child|maternity|homeo\w*|herbal|vet\w*|psychiatr\w*|physio\w*)\b/i;
const DERM_SEARCH_MIN_KM = 25;
const MAX_RESULTS = 12;

function haversineKm(lat1, lon1, lat2, lon2) {
  const radius = 6371;
  const toRad = (degrees) => (degrees * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLon = toRad(lon2 - lon1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) ** 2;
  return Math.round(radius * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a)) * 100) / 100;
}

function isDermatology(tags) {
  const name = `${tags.name || ""} ${tags["name:en"] || ""}`.toLowerCase();
  const strongName = DERM_STRONG.some((keyword) => name.includes(keyword));
  // The name wins over a stray speciality tag: "Manji Dental & Healthcare
  // Centre" is not a dermatologist even if OSM tags it dermatology, unless
  // the name itself also says skin/derma/cutaneous.
  if (NOT_DERM.test(name) && !strongName) return false;
  const speciality = `${tags["healthcare:speciality"] || ""};${tags.healthcare || ""}`.toLowerCase();
  if (speciality.includes("dermatolog")) return true;
  if (strongName) return true;
  return DERM_WEAK.some((keyword) => name.includes(keyword));
}

function formatAddress(tags) {
  if (tags["addr:full"]) return tags["addr:full"];
  const street = [tags["addr:housenumber"], tags["addr:street"]].filter(Boolean).join(" ");
  const parts = [street, tags["addr:suburb"] || tags["addr:neighbourhood"], tags["addr:city"]].filter(
    Boolean
  );
  return parts.join(", ") || "Address not listed";
}

async function fetchWithTimeout(url, init, timeoutMs, callerSignal) {
  const controller = new AbortController();
  const onCallerAbort = () => controller.abort();
  if (callerSignal) {
    if (callerSignal.aborted) controller.abort();
    else callerSignal.addEventListener("abort", onCallerAbort, { once: true });
  }
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...init, signal: controller.signal });
  } finally {
    clearTimeout(timer);
    if (callerSignal) callerSignal.removeEventListener("abort", onCallerAbort);
  }
}

function bboxAround(lat, lon, radiusKm) {
  const dLat = radiusKm / 111;
  const dLon = radiusKm / (111 * Math.cos((lat * Math.PI) / 180));
  return [lon - dLon, lat - dLat, lon + dLon, lat + dLat].map((value) => value.toFixed(4)).join(",");
}

async function photonQuery(term, lat, lon, bbox, signal) {
  const params = new URLSearchParams({
    q: term,
    lat: String(lat),
    lon: String(lon),
    bbox,
    limit: "40",
  });
  PHOTON_TAGS.forEach((tag) => params.append("osm_tag", tag));
  const response = await fetchWithTimeout(`${PHOTON_URL}?${params}`, {}, 8000, signal);
  if (!response.ok) throw new Error(`Photon HTTP ${response.status}`);
  return (await response.json()).features || [];
}

async function searchPhoton(lat, lon, radiusKm, signal) {
  const bbox = bboxAround(lat, lon, radiusKm);
  const results = await Promise.allSettled(
    PHOTON_TERMS.map((term) => photonQuery(term, lat, lon, bbox, signal))
  );
  if (results.every((result) => result.status === "rejected")) {
    throw new Error("Photon unavailable");
  }

  const elements = [];
  for (const result of results) {
    if (result.status !== "fulfilled") continue;
    for (const feature of result.value) {
      const properties = feature.properties || {};
      if (!properties.name || EXCLUDED_VALUES.has(properties.osm_value)) continue;
      const [featureLon, featureLat] = (feature.geometry && feature.geometry.coordinates) || [];
      elements.push({
        type: properties.osm_type,
        id: properties.osm_id,
        lat: featureLat,
        lon: featureLon,
        tags: {
          name: properties.name,
          [properties.osm_key]: properties.osm_value,
          "addr:housenumber": properties.housenumber,
          "addr:street": properties.street,
          "addr:suburb": properties.district || properties.locality,
          "addr:city": properties.city,
        },
      });
    }
  }
  return elements;
}

function buildOverpassQuery(lat, lon, radiusM) {
  const around = `(around:${radiusM},${lat},${lon})`;
  return `[out:json][timeout:8];
(
  nwr["healthcare"]${around};
  nwr["amenity"~"^(clinic|doctors|hospital)$"]${around};
);
out center tags;`;
}

async function queryOverpass(query, signal) {
  // Race the mirrors: one busy instance must not serialise the whole search
  // behind its timeout while the other could answer.
  const attempts = OVERPASS_URLS.map(async (url) => {
    const response = await fetchWithTimeout(
      url,
      { method: "POST", body: new URLSearchParams({ data: query }) },
      10000,
      signal
    );
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
  });
  return Promise.any(attempts);
}

function toPlaces(elements, lat, lon) {
  const places = [];
  for (const element of elements) {
    const centre = element.center || element;
    if (typeof centre.lat !== "number" || typeof centre.lon !== "number") continue;
    const tags = element.tags || {};
    const name = tags["name:en"] || tags.name;
    if (!name) continue;
    const dermatology = isDermatology(tags);
    const kind = (tags.amenity || tags.healthcare || "clinic").replace(/_/g, " ");
    places.push({
      id: `${element.type}/${element.id}`,
      name,
      lat: centre.lat,
      lon: centre.lon,
      distance_km: haversineKm(lat, lon, centre.lat, centre.lon),
      address: formatAddress(tags),
      phone: tags.phone || tags["contact:phone"] || null,
      category: dermatology
        ? "Dermatology"
        : kind.charAt(0).toUpperCase() + kind.slice(1),
      is_dermatology: dermatology,
    });
  }
  return places;
}

function dedupe(places) {
  const kept = [];
  for (const place of places.sort((a, b) => a.distance_km - b.distance_km)) {
    const normalised = place.name.trim().toLowerCase().replace(/\s+/g, " ");
    const duplicate = kept.some(
      (existing) =>
        existing.name.trim().toLowerCase().replace(/\s+/g, " ") === normalised &&
        haversineKm(existing.lat, existing.lon, place.lat, place.lon) < 1.5
    );
    if (!duplicate) kept.push(place);
  }
  return kept;
}

function rank(places, radiusKm) {
  const unique = dedupe(places);
  const dermatology = unique
    .filter(
      (place) =>
        place.is_dermatology && place.distance_km <= Math.max(radiusKm, DERM_SEARCH_MIN_KM)
    )
    .slice(0, 6);
  const general = unique
    .filter(
      (place) => !place.is_dermatology && place.distance_km <= radiusKm && !NOT_DERM.test(place.name)
    )
    .slice(0, MAX_RESULTS);
  return [...dermatology, ...general];
}

const CACHE_TTL_MS = 10 * 60 * 1000;

function cacheKey(lat, lon, radius) {
  // Rounded to ~1 km: repeat searches in the same area answer instantly,
  // a genuinely different spot is a different key.
  return `clinics:${lat.toFixed(2)},${lon.toFixed(2)},${radius}`;
}

function readCache(key) {
  try {
    const raw = sessionStorage.getItem(key);
    if (!raw) return null;
    const entry = JSON.parse(raw);
    if (!entry || Date.now() - entry.at > CACHE_TTL_MS) return null;
    return entry.body;
  } catch {
    return null;
  }
}

function writeCache(key, body) {
  try {
    sessionStorage.setItem(key, JSON.stringify({ at: Date.now(), body }));
  } catch {
    // Private mode / quota: caching is an optimisation, never a failure.
  }
}

export async function searchClinicsNear(lat, lon, radiusKm = 10, signal, onPartial) {
  const radius = Math.min(Math.max(1, Number(radiusKm) || 10), 50);
  const searchKm = Math.max(radius, DERM_SEARCH_MIN_KM);
  const key = cacheKey(lat, lon, radius);
  const cached = readCache(key);
  if (cached) return { ...cached, cached: true };

  const attribution = "© OpenStreetMap contributors, ODbL 1.0";
  const build = (photonPlaces, overpassPlaces) => {
    const clinics = rank([...photonPlaces, ...overpassPlaces], radius);
    if (!clinics.length) return null;
    return {
      clinics,
      radius_km: radius,
      dermatology_radius_km: searchKm,
      source:
        photonPlaces.length && overpassPlaces.length
          ? "photon+overpass"
          : photonPlaces.length
            ? "photon"
            : "overpass",
      attribution,
    };
  };

  // Photon (dermatology names to 25 km) and Overpass (everything within
  // the chosen radius) run in PARALLEL. Measured 2026-12-25 near Manawan:
  // one Photon query 5.5s, Overpass 6.3s -- sequentially that stacked to
  // 12s+ before retries; in parallel the slower tier is the ceiling, and
  // whichever answers first is shown immediately via onPartial while the
  // other finishes. Ranking/merging rules are unchanged.
  const photonPromise = searchPhoton(lat, lon, searchKm, signal)
    .then((elements) => toPlaces(elements, lat, lon))
    .catch((error) => {
      if (signal && signal.aborted) throw error;
      return [];
    });
  const overpassPromise = queryOverpass(
    buildOverpassQuery(lat, lon, Math.round(radius * 1000)),
    signal
  )
    .then((data) => toPlaces(data.elements || [], lat, lon))
    .catch((error) => {
      if (signal && signal.aborted) throw error;
      return [];
    });

  let photonPlaces = null;
  let overpassPlaces = null;
  const tagged = [
    photonPromise.then((places) => ({ tier: "photon", places })),
    overpassPromise.then((places) => ({ tier: "overpass", places })),
  ];
  const first = await Promise.race(tagged);
  if (first.tier === "photon") photonPlaces = first.places;
  else overpassPlaces = first.places;

  const partial = build(photonPlaces || [], overpassPlaces || []);
  if (partial && onPartial && !(signal && signal.aborted)) {
    onPartial({ ...partial, partial: true });
  }

  if (photonPlaces === null) photonPlaces = await photonPromise;
  if (overpassPlaces === null) overpassPlaces = await overpassPromise;

  const merged = build(photonPlaces, overpassPlaces);
  if (merged) {
    writeCache(key, merged);
    return merged;
  }

  const body = await backendClinics(lat, lon, radius, signal);
  const fallback = { ...body, dermatology_radius_km: radius };
  if (fallback.clinics && fallback.clinics.length) writeCache(key, fallback);
  return fallback;
}
