import { useEffect, useRef, useState } from "react";
import { clinics as fetchClinics, geocode, reverseGeocode } from "../api.js";
import SplitText from "../components/SplitText.jsx";
import { reveal, spotlight } from "../motion.js";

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

// The city a search is centred on, named by the backend's geocoder. A blank
// answer costs the label only, never the search.
async function cityName(lat, lon) {
  try {
    const found = await reverseGeocode(lat, lon);
    return (found && found.city) || "";
  } catch {
    return "";
  }
}

// What the page says about the centre it used. The city comes first, because a
// wrong city is the failure that matters and it has to be visible at a glance.
function deviceNote(accuracy, city) {
  const where = city ? "Showing clinics near " + city + ". " : "";
  if (typeof accuracy === "number" && accuracy > 2000) {
    const spread = "±" + Math.round(accuracy / 100) / 10 + " km";
    // Without a city name the line still has to say what the centre is: the
    // geocoder failing must not turn into a silent "Using your location".
    return where
      ? where +
          "Your browser's location is approximate (" +
          spread +
          "), so distances may be off — type your area above for an exact centre. "
      : "Your browser's location, accurate to about " +
          spread +
          " — type your area above for an exact centre. ";
  }
  if (typeof accuracy === "number") {
    return (where || "Using your location. ") +
      "(Accurate to about ±" +
      Math.max(5, Math.round(accuracy)) +
      " m.) ";
  }
  return where || "Using your location. ";
}

function getPosition(options) {
  return new Promise((resolve, reject) => {
    navigator.geolocation.getCurrentPosition(resolve, reject, options);
  });
}

// A fix this coarse is not a position, it is a region: a desktop browser with
// no GPS derives it from the network, and it can name a city the visitor is not
// in. Past this line the list is not shown on its own; the visitor can still ask
// for it. A phone's GPS fix (tens of metres) never comes near this.
const VERY_COARSE_ACCURACY_M = 20000;

// The last area the visitor typed, so the next visit starts from the place they
// named instead of a guess about where they are. It is never searched on its
// own: the box is only prefilled, and the Search button is theirs to press.
const LAST_AREA_KEY = "dermassist.lastArea";
const LAST_AREA_MAX_AGE_MS = 30 * 24 * 60 * 60 * 1000;

function readLastArea() {
  try {
    const raw = window.localStorage.getItem(LAST_AREA_KEY);
    if (!raw) return null;
    const saved = JSON.parse(raw);
    if (!saved || typeof saved.lat !== "number" || typeof saved.lon !== "number" || !saved.name) {
      return null;
    }
    if (!(Date.now() - Number(saved.at || 0) <= LAST_AREA_MAX_AGE_MS)) return null;
    return saved;
  } catch {
    return null;
  }
}

function saveLastArea(name, lat, lon) {
  try {
    window.localStorage.setItem(LAST_AREA_KEY, JSON.stringify({ name, lat, lon, at: Date.now() }));
  } catch {
    // Blocked or full storage costs the shortcut only, never the search.
  }
}

export default function Clinics() {
  const [place, setPlace] = useState("");
  const [status, setStatus] = useState({ text: "", kind: "" });
  const [sub, setSub] = useState("Dermatologists come first, then other skin clinics.");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState(null); // { body, rows, origin }
  // The last area the visitor typed, offered on the next visit.
  const [lastArea, setLastArea] = useState(null); // { name, lat, lon }
  // A fix too coarse to search on its own: held here until the visitor asks for
  // it, so a network guess never becomes a clinic list by itself.
  const [coarse, setCoarse] = useState(null); // { lat, lon, city, accuracy }

  const listRef = useRef(null);
  const placeInputRef = useRef(null);
  // Each search supersedes the previous one: its request is aborted and its
  // late answer, if one still arrives, is ignored by sequence number.
  const searchSeq = useRef(0);
  // A new tap supersedes the chain that is still running: its generation number
  // no longer matches, so its late answers are dropped. The browser's own
  // geolocation call cannot be aborted, only ignored.
  const locateGen = useRef(0);
  const abortRef = useRef(null);

  useEffect(
    () => () => {
      searchSeq.current += 1;
      locateGen.current += 1;
      if (abortRef.current) abortRef.current.abort();
    },
    []
  );

  // New cards stagger in like the rest of the view.
  useEffect(() => {
    if (result && listRef.current) reveal(listRef.current);
  }, [result]);

  // The pointer lights the card it is over. Attached once to the list, so
  // every result set is covered without re-attaching per card.
  useEffect(() => spotlight(listRef.current), []);

  // A page load never searches on its own. A city that arrives before the
  // visitor asks for anything reads as the page's own answer, and when that
  // city is wrong nothing on screen contradicts it. A granted permission is a
  // suggestion, and the last typed area is offered instead.
  useEffect(() => {
    const saved = readLastArea();
    if (saved) {
      setLastArea(saved);
      setPlace(saved.name);
    }
    if (!navigator.permissions || !navigator.geolocation) return undefined;
    let live = true;
    navigator.permissions
      .query({ name: "geolocation" })
      .then((permission) => {
        if (live && permission.state === "granted") {
          setStatus({
            text: "Location is already allowed for this site. Tap Use my location to see clinics near you.",
            kind: "",
          });
        }
      })
      .catch(() => {});
    return () => {
      live = false;
    };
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
    await searchPlace(place);
  }

  // One path for the typed field and the example chips, so both behave the same.
  async function searchPlace(value) {
    const query = String(value || "").trim();
    if (query.length < 2) {
      setStatus({ text: "Type your area, for example Gulberg, Lahore.", kind: "err" });
      return;
    }
    const seq = ++searchSeq.current;
    if (abortRef.current) abortRef.current.abort();
    // A typed place supersedes a location chain that is still running.
    locateGen.current += 1;
    setCoarse(null);
    const controller = new AbortController();
    abortRef.current = controller;

    setBusy(true);
    setStatus({ text: "Looking up " + query + "…", kind: "busy" });
    try {
      const found = await geocode(query, controller.signal);
      if (seq !== searchSeq.current) return;
      saveLastArea(found.label, found.lat, found.lon);
      setLastArea({ name: found.label, lat: found.lat, lon: found.lon });
      await search(found.lat, found.lon, "Near " + found.label + ". ");
    } catch (err) {
      if (seq !== searchSeq.current || (err && err.name === "AbortError")) return;
      setStatus({ text: err.message || "Could not find that place.", kind: "err" });
      setBusy(false);
    }
  }

  // The area the visitor used last time. Nothing is searched until they ask.
  async function useLastArea() {
    if (!lastArea) return;
    await search(lastArea.lat, lastArea.lon, "Near " + lastArea.name + ". ");
  }

  // A tap always starts a fresh chain; the previous one is cancelled instead of
  // being waited out, so the button is never dead and a retry takes effect at
  // once.
  async function onUseLocation() {
    const gen = ++locateGen.current;
    if (abortRef.current) abortRef.current.abort();
    setCoarse(null);
    await locateAndSearch(gen);
  }

  // The visitor asked for the list from a coarse fix anyway. It is searched with
  // the same warning line, so the list is never mistaken for an exact position.
  async function searchAnyway() {
    const held = coarse;
    setCoarse(null);
    if (!held) return;
    await search(held.lat, held.lon, deviceNote(held.accuracy, held.city));
  }

  async function locateAndSearch(gen) {
    setStatus({ text: "Finding your location…", kind: "busy" });
    setLoading(true);
    setBusy(true);

    let best = null;
    let lastError = null;
    if (navigator.geolocation) {
      // A precise, fresh fix is asked for first. The old order took a coarse
      // network fix, and a laptop's network fix can name a different city; only
      // when that precise fix fails is a coarse one asked for.
      const attempts = [
        { enableHighAccuracy: true, timeout: 12000, maximumAge: 0 },
        { enableHighAccuracy: false, timeout: 8000, maximumAge: 5 * 60 * 1000 },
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
        if (gen !== locateGen.current) return;
      }
    }
    if (gen !== locateGen.current) return;

    if (best) {
      const { latitude, longitude, accuracy } = best.coords;
      const city = await cityName(latitude, longitude);
      if (gen !== locateGen.current) return;
      if (typeof accuracy === "number" && accuracy > VERY_COARSE_ACCURACY_M) {
        setCoarse({ lat: latitude, lon: longitude, city, accuracy });
        setLoading(false);
        setBusy(false);
        // The block under the type box carries the message and the way forward;
        // a second copy in the status line would only repeat it.
        setStatus({ text: "", kind: "" });
        return;
      }
      await search(latitude, longitude, deviceNote(accuracy, city));
      return;
    }

    // No position, so no search. An IP-derived city is a guess about where the
    // visitor is, and a guess shown as a clinic list is worse than no list: the
    // page says what happened and hands them the type box instead.
    if (gen !== locateGen.current) return;
    setLoading(false);
    setBusy(false);
    setResult(null);
    setSub("Type your city or area to see skin clinics near you.");
    const code = lastError && lastError.code;
    setStatus({
      text:
        code === 1
          ? "Location permission is blocked for this site. Allow Location from the address bar (tap the lock/tune icon) and tap Use my location again, or type your city or area above."
          : code === 2
            ? "Your device could not determine its location. Type your city or area above, or turn on location services and tap Use my location again."
            : "Finding your location timed out. Type your city or area above, or tap Use my location again.",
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
        <SplitText as="h1" lines={["Skin doctors", "near you."]} />
        <p className="clin-sub">{sub}</p>
        <button
          className="btn"
          type="button"
          style={{ marginBottom: 12 }}
          aria-busy={busy}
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
          <button className="btn btn-quiet" type="submit" aria-busy={busy}>
            Search
          </button>
        </form>
        {!result && !loading && !busy && (
          <div>
            <p className="clin-intro">
              Dermatologists come first, then other skin clinics, nearest to the area you pick.
              Nothing is searched until you ask.
            </p>
            <div className="clin-chips">
              <span>Try</span>
              <button
                className="chip"
                type="button"
                onClick={() => {
                  setPlace("Gulberg, Lahore");
                  searchPlace("Gulberg, Lahore");
                }}
              >
                Gulberg
              </button>
              <button
                className="chip"
                type="button"
                onClick={() => {
                  setPlace("Lahore");
                  searchPlace("Lahore");
                }}
              >
                Lahore
              </button>
              <button className="chip" type="button" onClick={onUseLocation}>
                Use my location
              </button>
            </div>
          </div>
        )}
        {coarse && (
          <div className="clin-choice" role="group" aria-label="Search from an approximate position">
            <p>
              Your browser's location is only accurate to about ±
              {Math.round(coarse.accuracy / 100) / 10} km, so the clinics below may be
              the wrong city. Type your area above for exact results.
            </p>
            <button className="btn btn-quiet" type="button" onClick={searchAnyway}>
              Search anyway
            </button>
          </div>
        )}
        {lastArea && !result && (
          <p className="clin-last">
            Last time: {lastArea.name}
            <button className="btn btn-quiet" type="button" onClick={useLastArea}>
              Search
            </button>
          </p>
        )}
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
