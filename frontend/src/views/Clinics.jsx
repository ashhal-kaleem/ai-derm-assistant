import { useEffect, useRef, useState } from "react";
import { clinics as fetchClinics, geocode, reverseGeocode } from "../api.js";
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
//
// One IP lookup serves the whole visit: the device-versus-IP cross-check must
// not cost a request on every tap.
const IP_CACHE_MS = 10 * 60 * 1000;
let ipCache = null; // { at, value }

// A device fix and an IP fix this far apart are not the same place. Searching
// one of them silently is what showed a Nashik visitor clinics in Nagpur.
const CROSS_CHECK_KM = 100;

function distanceKm(lat1, lon1, lat2, lon2) {
  const toRad = (deg) => (deg * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLon = toRad(lon2 - lon1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) ** 2;
  return 6371 * 2 * Math.asin(Math.min(1, Math.sqrt(a)));
}

async function getIpLocation(signal) {
  if (ipCache && Date.now() - ipCache.at < IP_CACHE_MS) return ipCache.value;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 6000);
  const onAbort = () => controller.abort();
  if (signal) {
    if (signal.aborted) controller.abort();
    else signal.addEventListener("abort", onAbort, { once: true });
  }
  try {
    const response = await fetch("https://ipwho.is/", {
      cache: "no-store",
      signal: controller.signal,
    });
    const data = await response.json();
    if (!data.success || typeof data.latitude !== "number" || typeof data.longitude !== "number") {
      throw new Error("IP location lookup failed");
    }
    const value = { lat: data.latitude, lon: data.longitude, city: data.city || "" };
    ipCache = { at: Date.now(), value };
    return value;
  } finally {
    clearTimeout(timer);
    if (signal) signal.removeEventListener("abort", onAbort);
  }
}

// The city a search is centred on, named by the backend's geocoder. A blank
// answer costs the label only, never the search.
async function cityName(lat, lon, signal) {
  try {
    const found = await reverseGeocode(lat, lon, signal);
    return (found && found.city) || "";
  } catch {
    return "";
  }
}

// What the page says about the centre it used. The city comes first, because a
// wrong city is the failure that matters and it has to be visible at a glance.
function deviceNote(accuracy, city) {
  const where = city ? "Showing clinics near " + city + ". " : "Using your location. ";
  if (typeof accuracy === "number" && accuracy > 2000) {
    return (
      where +
      "Your browser's location is approximate (±" +
      Math.round(accuracy / 100) / 10 +
      " km), so distances may be off — type your area above for an exact centre. "
    );
  }
  if (typeof accuracy === "number") {
    return where + "(Accurate to about ±" + Math.max(5, Math.round(accuracy)) + " m.) ";
  }
  return where;
}

function getPosition(options) {
  return new Promise((resolve, reject) => {
    navigator.geolocation.getCurrentPosition(resolve, reject, options);
  });
}

// A position coarser than this is a network fix, not a GPS one, and a network
// fix can name a different city. The visitor confirms it before a list appears
// under it.
const COARSE_ACCURACY_M = 500;

// Two taps that land within a kilometre of each other are the same centre: the
// page says so instead of showing the same list as if it were new.
const REPEAT_CENTRE_KM = 1;

// The last area the visitor typed, so the next visit starts from the place they
// actually named instead of a guess about where they are.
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
  const [sub, setSub] = useState("Tap Use my location, or type your area, to see skin clinics near you.");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState(null); // { body, rows, origin }
  // Set only when the device fix and the IP fix name different cities: nothing
  // is searched until the visitor picks one.
  const [choice, setChoice] = useState(null); // { device, ip, accuracy }
  // Set when the position is too coarse to trust: the city is confirmed before
  // any list is shown.
  const [confirm, setConfirm] = useState(null); // { lat, lon, city, accuracy }
  // The last area the visitor typed, offered on the next visit.
  const [lastArea, setLastArea] = useState(null); // { name, lat, lon }
  // Set when a tap landed on the centre already on screen.
  const [nudge, setNudge] = useState(false);

  const listRef = useRef(null);
  const placeInputRef = useRef(null);
  const lastCentre = useRef(null); // { lat, lon, city }
  // Each search supersedes the previous one: its request is aborted and its
  // late answer, if one still arrives, is ignored by sequence number.
  const searchSeq = useRef(0);
  // A new tap supersedes the chain that is still running: its generation number
  // no longer matches, so its late answers are dropped and its IP request is
  // aborted. The browser's own geolocation call cannot be aborted, only ignored.
  const locateGen = useRef(0);
  const ipAbortRef = useRef(null);
  const abortRef = useRef(null);

  useEffect(
    () => () => {
      searchSeq.current += 1;
      locateGen.current += 1;
      if (abortRef.current) abortRef.current.abort();
      if (ipAbortRef.current) ipAbortRef.current.abort();
    },
    []
  );

  // New cards stagger in like the rest of the view.
  useEffect(() => {
    if (result && listRef.current) reveal(listRef.current);
  }, [result]);

  // A page load never searches on its own. A city that arrives before the
  // visitor asks for anything reads as the page's own answer, and when that
  // city is wrong there is nothing on screen to contradict it. A granted
  // permission is a suggestion, and the last typed area is offered instead.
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

  async function search(lat, lon, originNote = "", options = {}) {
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
        const tail = dermatologistsWithin
          ? "Dermatologists first within " + SEARCH_RADIUS_KM + " km, then other clinics."
          : "No dermatologist is listed within " +
            SEARCH_RADIUS_KM +
            " km. These hospitals and clinics may have a skin OPD.";
        // A tap that lands on the centre already on screen has to say so: the
        // same list appearing again looks like the button did nothing.
        const previous = lastCentre.current;
        const repeated =
          Boolean(options.fromLocation) &&
          Boolean(previous) &&
          distanceKm(lat, lon, previous.lat, previous.lon) <= REPEAT_CENTRE_KM;
        if (options.fromLocation) {
          lastCentre.current = { lat, lon, city: options.city || "" };
        }
        setNudge(repeated);
        setSub(
          repeated
            ? "Same location as before (" +
              (options.city || (previous && previous.city) || "this spot") +
              "). Not right? Type your area above. " +
              tail
            : originNote + tail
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
    // A typed place supersedes a location chain that is still running.
    locateGen.current += 1;
    if (ipAbortRef.current) ipAbortRef.current.abort();
    setChoice(null);
    const controller = new AbortController();
    abortRef.current = controller;

    setBusy(true);
    setStatus({ text: "Looking up " + query + "…", kind: "busy" });
    try {
      const found = await geocode(query, controller.signal);
      if (seq !== searchSeq.current) return;
      saveLastArea(found.label, found.lat, found.lon);
      setLastArea({ name: found.label, lat: found.lat, lon: found.lon });
      setConfirm(null);
      setNudge(false);
      await search(found.lat, found.lon, "Near " + found.label + ". ");
    } catch (err) {
      if (seq !== searchSeq.current || (err && err.name === "AbortError")) return;
      setStatus({ text: err.message || "Could not find that place.", kind: "err" });
      setBusy(false);
    }
  }

  // A tap always starts a fresh chain; the previous one is cancelled instead of
  // being waited out, so the button is never dead and a retry takes effect at
  // once.
  async function onUseLocation() {
    const gen = ++locateGen.current;
    if (abortRef.current) abortRef.current.abort();
    if (ipAbortRef.current) ipAbortRef.current.abort();
    const ipController = new AbortController();
    ipAbortRef.current = ipController;
    setChoice(null);
    setConfirm(null);
    await locateAndSearch(gen, ipController.signal);
  }

  // The visitor picked which of the two candidate centres to search from.
  async function useChoice(picked) {
    setChoice(null);
    locateGen.current += 1;
    if (ipAbortRef.current) ipAbortRef.current.abort();
    await search(
      picked.lat,
      picked.lon,
      "Showing clinics near " + (picked.city || "the chosen location") + ". ",
      { fromLocation: true, city: picked.city || "" }
    );
  }

  // The visitor confirmed the city the browser reported.
  async function useConfirmed() {
    const picked = confirm;
    setConfirm(null);
    if (!picked) return;
    await search(picked.lat, picked.lon, deviceNote(picked.accuracy, picked.city), {
      fromLocation: true,
      city: picked.city,
    });
  }

  // The city was wrong: nothing is searched, and the box is ready for an area.
  function rejectConfirmed() {
    setConfirm(null);
    setLoading(false);
    setBusy(false);
    setNudge(true);
    setStatus({
      text: "No search was made. Type your area above and tap Search, or tap Use my location again.",
      kind: "",
    });
    if (placeInputRef.current) placeInputRef.current.focus();
  }

  // The area the visitor used last time, offered instead of a guess about
  // where they are.
  async function useLastArea() {
    if (!lastArea) return;
    setNudge(false);
    await search(lastArea.lat, lastArea.lon, "Near " + lastArea.name + ". ");
  }

  async function locateAndSearch(gen, ipSignal) {
    setStatus({ text: "Finding your location…", kind: "busy" });
    setLoading(true);
    setBusy(true);

    // The IP lookup runs alongside the device fix, so the cross-check costs no
    // extra wait. A failure here is silent: a device fix alone is still usable.
    const ipPromise = getIpLocation(ipSignal).catch(() => null);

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
      const ipLocation = await ipPromise;
      if (gen !== locateGen.current) return;

      // Two positions this far apart are not one city, and guessing between them
      // is exactly what showed the wrong one. Ask instead.
      if (
        ipLocation &&
        distanceKm(latitude, longitude, ipLocation.lat, ipLocation.lon) > CROSS_CHECK_KM
      ) {
        const [deviceCity, ipCity] = await Promise.all([
          cityName(latitude, longitude, ipSignal),
          cityName(ipLocation.lat, ipLocation.lon, ipSignal),
        ]);
        if (gen !== locateGen.current) return;
        setChoice({
          device: { lat: latitude, lon: longitude, city: deviceCity },
          ip: { lat: ipLocation.lat, lon: ipLocation.lon, city: ipCity || ipLocation.city || "" },
          accuracy,
        });
        setLoading(false);
        setBusy(false);
        setStatus({
          text: "Your device and your internet connection point to different cities. Pick the one to search from.",
          kind: "",
        });
        return;
      }

      const city = await cityName(latitude, longitude, ipSignal);
      if (gen !== locateGen.current) return;
      const coarse = typeof accuracy !== "number" || accuracy > COARSE_ACCURACY_M;
      // A coarse (network) fix is a guess about the city, so the visitor
      // confirms it before a list appears under it. A GPS-quality fix is not
      // questioned.
      if (coarse && city) {
        setConfirm({ lat: latitude, lon: longitude, city, accuracy });
        setLoading(false);
        setBusy(false);
        setStatus({
          text: "Your browser gave an approximate position. Confirm the city before the list is shown.",
          kind: "",
        });
        return;
      }
      await search(latitude, longitude, deviceNote(accuracy, city), {
        fromLocation: true,
        city,
      });
      return;
    }

    // Old-frontend fallback: approximate IP location instead of a dead end.
    // It is labelled approximate because clinics and Directions will start
    // from that city-level centre, not from the visitor's exact position.
    try {
      const ipLocation = await ipPromise;
      if (!ipLocation) throw new Error("IP location lookup failed");
      if (gen !== locateGen.current) return;
      const city =
        (await cityName(ipLocation.lat, ipLocation.lon, ipSignal)) || ipLocation.city || "";
      if (gen !== locateGen.current) return;
      const note =
        "Showing clinics near " +
        (city || "your internet location") +
        ". Exact location unavailable (" +
        locationReason(lastError) +
        "), so this uses your approximate IP location. Allow location or type your area for exact nearby clinics and directions. ";
      await search(ipLocation.lat, ipLocation.lon, note);
      return;
    } catch {
      // Fall through to the exact browser error below.
    }

    if (gen !== locateGen.current) return;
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
          aria-busy={busy}
          onClick={onUseLocation}
        >
          Use my location
        </button>
        <form
          className={`clin-place${nudge ? " clin-place-nudge" : ""}`}
          autoComplete="off"
          onSubmit={onPlaceSubmit}
        >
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
        {lastArea && !result && (
          <p className="clin-last">
            Last time: {lastArea.name}
            <button className="btn btn-quiet" type="button" onClick={useLastArea}>
              Search
            </button>
          </p>
        )}
        {confirm && (
          <div className="clin-choice" role="group" aria-label="Confirm the city">
            <p>
              We think you are in <strong>{confirm.city}</strong>. Is that right?
            </p>
            <button className="btn btn-quiet" type="button" onClick={useConfirmed}>
              Yes, that's right
            </button>
            <button className="btn btn-quiet" type="button" onClick={rejectConfirmed}>
              No, let me change
            </button>
          </div>
        )}
        {choice && (
          <div className="clin-choice" role="group" aria-label="Choose the place to search from">
            <p>
              Your device says {choice.device.city || "one place"}, your internet connection says{" "}
              {choice.ip.city || "another"}. Which one should I use?
            </p>
            <button className="btn btn-quiet" type="button" onClick={() => useChoice(choice.device)}>
              Device location{choice.device.city ? " (" + choice.device.city + ")" : ""}
            </button>
            <button className="btn btn-quiet" type="button" onClick={() => useChoice(choice.ip)}>
              Internet location{choice.ip.city ? " (" + choice.ip.city + ")" : ""}
            </button>
          </div>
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
