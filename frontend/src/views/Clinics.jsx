import { useEffect, useRef, useState } from "react";
import { clinics as fetchClinics, geocode } from "../api.js";
import { reveal } from "../motion.js";

// The list splits at 10 km so "near me" keeps meaning near me, while the search
// itself asks Google for 25 km: skin doctors are sparse, and the nearest ones
// outside the 10 km band are worth showing under their own heading.
const SEARCH_RADIUS_KM = 10;
const SEARCH_RADIUS_ASKED_KM = 25;

// A maps search the visitor can act on when this list is empty. Built from the
// coordinates they shared, so it opens on their own area rather than a guess.
function mapsSearchUrl(origin) {
  const query = encodeURIComponent("dermatologist near me");
  if (origin && typeof origin.lat === "number" && typeof origin.lon === "number") {
    return "https://www.google.com/maps/search/" + query + "/@" + origin.lat + "," + origin.lon + ",12z";
  }
  return "https://www.google.com/maps/search/" + query;
}

// Directions destination is the named clinic and its address, not a bare
// latitude/longitude: a bare pin makes Google snap to whatever business or
// street is closest to that point, so the route appears to end somewhere else.
// Origin remains the exact position the visitor shared (or the typed-area centre).
function directionsUrl(clinic, origin) {
  const address = clinic.address ? clinic.address : "";
  const destination = [clinic.name, address].filter(Boolean).join(", ");
  if (!destination && (typeof clinic.lat !== "number" || typeof clinic.lon !== "number")) {
    return null;
  }
  const params = new URLSearchParams({
    api: "1",
    destination: destination || clinic.lat + "," + clinic.lon,
    travelmode: "driving",
    dir_action: "navigate",
  });
  if (origin && typeof origin.lat === "number" && typeof origin.lon === "number") {
    params.set("origin", origin.lat + "," + origin.lon);
  }
  return "https://www.google.com/maps/dir/?" + params.toString();
}

function locationReason(error) {
  if (!navigator.geolocation) return "this browser does not support location";
  if (error && error.code === 1) return "location permission is blocked for this site";
  if (error && error.code === 2) return "your device could not determine its location";
  if (error && error.code === 3) return "the location request timed out";
  return "your exact location was unavailable";
}

// The old frontend never left the visitor with a dead end: when the browser
// could not supply a device fix, it used an approximate IP location and said
// so. Keep that fallback, but never disguise it as an exact position.
async function getIpLocation() {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 6000);
  try {
    const response = await fetch("https://ipwho.is/", {
      cache: "no-store",
      signal: controller.signal,
    });
    const data = await response.json();
    if (!data.success || typeof data.latitude !== "number" || typeof data.longitude !== "number") {
      throw new Error("IP location lookup failed");
    }
    return { lat: data.latitude, lon: data.longitude, city: data.city || "" };
  } finally {
    clearTimeout(timer);
  }
}

function getPosition(options) {
  return new Promise((resolve, reject) => {
    navigator.geolocation.getCurrentPosition(resolve, reject, options);
  });
}

export default function Clinics() {
  const [place, setPlace] = useState("");
  const [status, setStatus] = useState({ text: "", kind: "" });
  const [sub, setSub] = useState("Dermatologists come first, then other skin clinics.");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState(null); // { body, rows, origin }

  const listRef = useRef(null);
  const placeInputRef = useRef(null);
  // Each search supersedes the previous one: its request is aborted and its
  // late answer, if one still arrives, is ignored by sequence number.
  const searchSeq = useRef(0);
  const locatingRef = useRef(false);
  const abortRef = useRef(null);

  useEffect(
    () => () => {
      searchSeq.current += 1;
      if (abortRef.current) abortRef.current.abort();
    },
    []
  );

  // New cards stagger in like the rest of the view.
  useEffect(() => {
    if (result && listRef.current) reveal(listRef.current);
  }, [result]);

  const autoLocationStarted = useRef(false);
  useEffect(() => {
    if (autoLocationStarted.current || !navigator.permissions || !navigator.geolocation) return;
    autoLocationStarted.current = true;
    navigator.permissions
      .query({ name: "geolocation" })
      .then((permission) => {
        if (permission.state === "granted") onUseLocation();
      })
      .catch(() => {});
    // onUseLocation is the button handler; this runs once on mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function search(lat, lon, originNote = "") {
    const seq = ++searchSeq.current;
    if (abortRef.current) abortRef.current.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setStatus({ text: "Finding skin doctors near this spot…", kind: "busy" });
    setLoading(true);
    setBusy(true);
    try {
      const body = await fetchClinics(lat, lon, SEARCH_RADIUS_ASKED_KM, controller.signal);
      if (seq !== searchSeq.current) return;

      if (body && body.status === "unavailable") {
        setResult(null);
        setStatus({
          text: body.message || "The clinic search is unavailable right now. Please try again in a minute.",
          kind: "err",
        });
        return;
      }

      const foundRows = (body && body.clinics) || [];
      const withinRows = foundRows.filter(
        (clinic) => typeof clinic.distance_km !== "number" || clinic.distance_km <= SEARCH_RADIUS_KM
      );
      const outsideDermatologists = foundRows.filter(
        (clinic) =>
          clinic.is_dermatology &&
          typeof clinic.distance_km === "number" &&
          clinic.distance_km > SEARCH_RADIUS_KM
      );
      const rows = [...withinRows, ...outsideDermatologists];
      setResult({ body, rows, origin: { lat, lon } });

      if (rows.length) {
        const dermatologistsWithin = withinRows.filter((clinic) => clinic.is_dermatology).length;
        setSub(
          originNote +
            (dermatologistsWithin
              ? "Dermatologists first within " + SEARCH_RADIUS_KM + " km, then other clinics."
              : "No dermatologist is listed within " +
                SEARCH_RADIUS_KM +
                " km. These hospitals and clinics may have a skin OPD.")
        );
        // The radius on screen is the one the API actually searched, never the
        // one the page asked for: a 25 km clinic under a "10 km" label is a lie.
        const answeredKm = typeof body.radius_km === "number" ? body.radius_km : SEARCH_RADIUS_ASKED_KM;
        setStatus({
          text:
            "Within " +
            answeredKm +
            " km." +
            (outsideDermatologists.length
              ? " Nearest dermatologists outside " + SEARCH_RADIUS_KM + " km are listed below."
              : ""),
          kind: "",
        });
      } else {
        const searched = body && typeof body.radius_km === "number" ? body.radius_km : SEARCH_RADIUS_ASKED_KM;
        setStatus({
          text: originNote + "No skin doctors are listed within " + searched + " km of this spot.",
          kind: "err",
        });
      }
    } catch (err) {
      if (seq !== searchSeq.current || (err && err.name === "AbortError")) return;
      setResult(null);
      setStatus({ text: err.message || "Could not find clinics near you.", kind: "err" });
    } finally {
      if (seq === searchSeq.current) {
        setLoading(false);
        setBusy(false);
      }
    }
  }

  // A typed place goes through the same search path as a shared location, so a
  // refused permission leaves the page working.
  async function onPlaceSubmit(event) {
    event.preventDefault();
    const query = place.trim();
    if (query.length < 2) {
      setStatus({ text: "Type your area, for example Gulberg, Lahore.", kind: "err" });
      return;
    }
    const seq = ++searchSeq.current;
    if (abortRef.current) abortRef.current.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setBusy(true);
    setStatus({ text: "Looking up " + query + "…", kind: "busy" });
    try {
      const found = await geocode(query, controller.signal);
      if (seq !== searchSeq.current) return;
      await search(found.lat, found.lon, "Near " + found.label + ". ");
    } catch (err) {
      if (seq !== searchSeq.current || (err && err.name === "AbortError")) return;
      setStatus({ text: err.message || "Could not find that place.", kind: "err" });
      setBusy(false);
    }
  }

  async function onUseLocation() {
    if (locatingRef.current) return;
    locatingRef.current = true;
    try {
      await locateAndSearch();
    } finally {
      locatingRef.current = false;
    }
  }

  async function locateAndSearch() {
    setStatus({ text: "Finding your location…", kind: "busy" });
    setLoading(true);
    setBusy(true);

    let best = null;
    let lastError = null;
    if (navigator.geolocation) {
      // Exact sequence from the old frontend that worked: a fast network fix
      // first (a recent cached fix is accepted), and only if that fails, one
      // high-accuracy GPS/Wi-Fi attempt. Forcing a fresh fix and then a
      // refinement round made the page slower and more failure-prone.
      const attempts = [
        { enableHighAccuracy: false, timeout: 15000, maximumAge: 10 * 60 * 1000 },
        { enableHighAccuracy: true, timeout: 20000, maximumAge: 0 },
      ];
      for (const options of attempts) {
        try {
          best = await getPosition(options);
          lastError = null;
          break;
        } catch (error) {
          lastError = error;
          if (error && error.code === 1) break;
        }
      }
    }
    if (best) {
      const { latitude, longitude, accuracy } = best.coords;
      const note =
        typeof accuracy === "number" && accuracy > 2000
          ? "Your browser's location is approximate (±" +
            Math.round(accuracy / 100) / 10 +
            " km), so distances may be off — type your area above for an exact centre. "
          : typeof accuracy === "number"
            ? "Using your location (accurate to about ±" +
              Math.max(5, Math.round(accuracy)) +
              " m). "
            : "Using your shared location. ";
      await search(latitude, longitude, note);
      return;
    }

    // Old-frontend fallback: approximate IP location instead of a dead end.
    // It is labelled approximate because clinics and Directions will start
    // from that city-level centre, not from the visitor's exact position.
    try {
      const ipLocation = await getIpLocation();
      const note =
        "Exact location unavailable (" +
        locationReason(lastError) +
        "), so this uses your approximate IP location" +
        (ipLocation.city ? " near " + ipLocation.city : "") +
        ". Allow location or type your area for exact nearby clinics and directions. ";
      await search(ipLocation.lat, ipLocation.lon, note);
      return;
    } catch {
      // Fall through to the exact browser error below.
    }

    setLoading(false);
    setBusy(false);
    const code = lastError && lastError.code;
    setStatus({
      text:
        code === 1
          ? "Location permission is blocked for this site. Tap the lock/tune icon in the address bar, allow Location, then try again — or type your area above."
          : code === 2
            ? "Your device could not determine its location. Turn on GPS/location services and Wi-Fi, then try again — or type your area above."
            : "Finding your location timed out. Try again outdoors or near a window — or type your area above.",
      kind: "err",
    });
    if (placeInputRef.current) placeInputRef.current.focus();
  }

  const rows = result ? result.rows : [];
  const body = result ? result.body : null;
  const searchedKm = body && typeof body.radius_km === "number" ? body.radius_km : SEARCH_RADIUS_ASKED_KM;
  const withinCount = rows.filter(
    (row) => typeof row.distance_km !== "number" || row.distance_km <= SEARCH_RADIUS_KM
  ).length;

  return (
    <>
      <div className="clin-head">
        <h1>
          Skin doctors
          <br />
          near you.
        </h1>
        <p className="clin-sub">{sub}</p>
        <button
          className="btn"
          type="button"
          style={{ marginBottom: 12 }}
          disabled={busy}
          onClick={onUseLocation}
        >
          Use my location
        </button>
        <form className="clin-place" autoComplete="off" onSubmit={onPlaceSubmit}>
          <input
            ref={placeInputRef}
            type="search"
            name="q"
            placeholder="Or type your area — e.g. Gulberg, Lahore"
            aria-label="Town or area"
            value={place}
            onChange={(event) => setPlace(event.target.value)}
          />
          <button className="btn btn-quiet" type="submit" disabled={busy}>
            Search
          </button>
        </form>
        <p
          className={`status${status.kind ? " " + status.kind : ""}${status.text ? "" : " hidden"}`}
          role="status"
          aria-live="polite"
        >
          {status.text}
        </p>
      </div>
      <div className="clin-listcol">
        <div ref={listRef}>
          {loading && (
            <>
              {[0, 1, 2].map((i) => (
                <div className="skeleton" key={i}>
                  <span></span>
                  <span></span>
                  <span></span>
                </div>
              ))}
            </>
          )}
          {!loading && result && rows.length === 0 && (
            <div className="clinic-empty" data-reveal>
              <h3>Nothing listed nearby</h3>
              <p>
                {"Google has no skin clinic listed within " +
                  searchedKm +
                  " km of this spot. That does not mean there are none: it means this area is not mapped yet."}
              </p>
              <a className="btn" href={mapsSearchUrl(result.origin)} target="_blank" rel="noopener">
                Search dermatologists on Google Maps
              </a>
              <p className="clinic-empty-hint">
                Opens Google Maps in a new tab, centred on where you searched.
              </p>
            </div>
          )}
          {!loading &&
            rows.map((clinic, index) => {
              const directions = directionsUrl(clinic, result.origin);
              const tagText = clinic.is_dermatology ? "Dermatologist" : clinic.category;
              const bits = [];
              if (typeof clinic.distance_km === "number") {
                bits.push(clinic.distance_km.toFixed(1) + " km away (straight line)");
              }
              if (clinic.address) bits.push(clinic.address);
              return (
                <div key={clinic.name + "-" + index}>
                  {index === 0 && withinCount > 0 && (
                    <h2 className="clinic-section">Within {SEARCH_RADIUS_KM} km</h2>
                  )}
                  {index === withinCount && withinCount < rows.length && (
                    <>
                      <h2 className="clinic-section">Nearest dermatologists</h2>
                      <p className="clinic-section-note">Outside your {SEARCH_RADIUS_KM} km radius.</p>
                    </>
                  )}
                  <div className="clinic" data-reveal>
                    <div>
                      <h3>
                        {clinic.maps_url ? (
                          <a href={clinic.maps_url} target="_blank" rel="noopener">
                            {clinic.name || "Skin clinic"}
                          </a>
                        ) : (
                          clinic.name || "Skin clinic"
                        )}
                      </h3>
                      {tagText && (
                        <span className={clinic.is_dermatology ? "tag tag-derm" : "tag"}>{tagText}</span>
                      )}
                      <p className="meta">{bits.join(" — ") || "Nearby"}</p>
                    </div>
                    {directions && (
                      <a className="dir" href={directions} target="_blank" rel="noopener">
                        Directions &rarr;
                      </a>
                    )}
                  </div>
                </div>
              );
            })}
        </div>
        {result && rows.length > 0 && (
          <p className="data-credit">
            {(body && body.attribution) || "Powered by Google"} — clinic data from Google Places
          </p>
        )}
      </div>
    </>
  );
}
