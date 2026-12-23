import { useEffect, useMemo, useRef, useState } from "react";
import { clinics, geocode } from "../api.js";
import { reveal } from "../motion.js";

// One radius, chosen for the user: 10 km around the shared location or the
// typed area, so the list is the visitor's own neighbourhood first. The API
// widens to 25, then 50 km when that finds too little, and says which radius
// answered. There is no radius control, because every card already shows its
// own distance and the only thing worth choosing here is the place.
// The API allows 50 km, and that is what the page asks for: one radius, no ladder.
const SEARCH_RADIUS_KM = 50;

// Map geometry. Tiles come straight from OpenStreetMap: no key, no third-party
// script, and every clinic gets a pin.
const TILE_SIZE = 256;
const TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const MIN_ZOOM = 3;
const MAX_ZOOM = 16;
// Room left around the outermost pin so a marker is never clipped by the edge.
const PIN_MARGIN = 88;
// Minimum on-screen gap between two pins before the second is pushed aside.
const PIN_GAP = 24;

function lonToWorldX(lon, zoom) {
  return ((lon + 180) / 360) * Math.pow(2, zoom) * TILE_SIZE;
}

function latToWorldY(lat, zoom) {
  const rad = (lat * Math.PI) / 180;
  const merc = Math.log(Math.tan(Math.PI / 4 + rad / 2));
  return ((1 - merc / Math.PI) / 2) * Math.pow(2, zoom) * TILE_SIZE;
}

function fitZoom(points, width, height) {
  const lats = points.map((p) => p.lat);
  const lons = points.map((p) => p.lon);
  const minLat = Math.min(...lats);
  const maxLat = Math.max(...lats);
  const minLon = Math.min(...lons);
  const maxLon = Math.max(...lons);
  for (let zoom = MAX_ZOOM; zoom >= MIN_ZOOM; zoom -= 1) {
    const spanX = Math.abs(lonToWorldX(maxLon, zoom) - lonToWorldX(minLon, zoom));
    const spanY = Math.abs(latToWorldY(minLat, zoom) - latToWorldY(maxLat, zoom));
    if (spanX <= width - PIN_MARGIN && spanY <= height - PIN_MARGIN) return zoom;
  }
  return MIN_ZOOM;
}

// A maps search the visitor can act on when this list is empty. Built from the
// coordinates they shared, so it opens on their own area rather than a guess.
function mapsSearchUrl(origin) {
  const query = encodeURIComponent("dermatologist near me");
  if (origin && typeof origin.lat === "number" && typeof origin.lon === "number") {
    return "https://www.google.com/maps/search/" + query + "/@" + origin.lat + "," + origin.lon + ",12z";
  }
  return "https://www.google.com/maps/search/" + query;
}

// Directions links come from third-party map data. Only an https URL is ever
// rendered as an href; anything else (a javascript: scheme, a bare host) is
// dropped rather than trusted.
function safeDirectionsUrl(url) {
  if (typeof url !== "string") return null;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" ? parsed.href : null;
  } catch {
    return null;
  }
}

function computeMap(origin, rows, width, height) {
  const points = [{ lat: origin.lat, lon: origin.lon }].concat(
    rows.map((c) => ({ lat: c.lat, lon: c.lon }))
  );
  const zoom = fitZoom(points, width, height);
  // Centre on the middle of the result set, not on the visitor: centring on
  // the visitor pushes the furthest clinics off the edge of a short map.
  const lats = points.map((p) => p.lat);
  const lons = points.map((p) => p.lon);
  const centreLat = (Math.min(...lats) + Math.max(...lats)) / 2;
  const centreLon = (Math.min(...lons) + Math.max(...lons)) / 2;
  const originX = lonToWorldX(centreLon, zoom) - width / 2;
  const originY = latToWorldY(centreLat, zoom) - height / 2;

  const tiles = [];
  const firstTileX = Math.floor(originX / TILE_SIZE);
  const firstTileY = Math.floor(originY / TILE_SIZE);
  const lastTileX = Math.floor((originX + width) / TILE_SIZE);
  const lastTileY = Math.floor((originY + height) / TILE_SIZE);
  const maxTile = Math.pow(2, zoom);
  for (let x = firstTileX; x <= lastTileX; x += 1) {
    for (let y = firstTileY; y <= lastTileY; y += 1) {
      if (y < 0 || y >= maxTile) continue;
      const wrappedX = ((x % maxTile) + maxTile) % maxTile;
      tiles.push({
        key: `${x}/${y}`,
        src: TILE_URL.replace("{z}", zoom).replace("{x}", wrappedX).replace("{y}", y),
        left: x * TILE_SIZE - originX,
        top: y * TILE_SIZE - originY,
      });
    }
  }

  // One pin per clinic, always numbered to match the list. Two clinics a few
  // metres apart would land on the same pixel, so a pin that collides is
  // pushed out along a small spiral until it clears its neighbours. Numbering
  // stays 1..N: no merging, no renumbering, no unreadable stack.
  const placed = [];
  const pins = rows.map((clinic, index) => {
    const baseX = lonToWorldX(clinic.lon, zoom) - originX;
    const baseY = latToWorldY(clinic.lat, zoom) - originY;
    let x = baseX;
    let y = baseY;
    let attempt = 0;
    while (placed.some((p) => Math.hypot(p.x - x, p.y - y) < PIN_GAP) && attempt < 48) {
      const angle = attempt * 2.4;
      const radius = 12 + attempt * 2.4;
      x = baseX + Math.cos(angle) * radius;
      y = baseY + Math.sin(angle) * radius;
      attempt += 1;
    }
    placed.push({ x, y });
    return {
      key: index,
      number: index + 1,
      derm: Boolean(clinic.is_dermatology),
      title: index + 1 + ". " + (clinic.name || "Skin clinic"),
      left: x,
      top: y,
    };
  });

  return {
    tiles,
    pins,
    you: {
      left: lonToWorldX(origin.lon, zoom) - originX,
      top: latToWorldY(origin.lat, zoom) - originY,
    },
  };
}

export default function Clinics() {
  const [place, setPlace] = useState("");
  const [status, setStatus] = useState({ text: "", kind: "" });
  const [sub, setSub] = useState("Dermatologists come first, then other skin clinics.");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState(null); // { body, rows, origin }
  const [mapSize, setMapSize] = useState({ width: 640, height: 320 });

  const mapRef = useRef(null);
  const listRef = useRef(null);
  const placeInputRef = useRef(null);
  // Each search supersedes the previous one: its request is aborted and its
  // late answer, if one still arrives, is ignored by sequence number. A slow
  // first search can no longer overwrite a newer one's list and map.
  const searchSeq = useRef(0);
  const abortRef = useRef(null);

  // The map box is sized by the grid and changes when the list grows, the
  // fonts land and the window resizes. Watch the element itself instead of
  // guessing when layout has settled.
  useEffect(() => {
    const element = mapRef.current;
    if (!element || typeof ResizeObserver !== "function") return undefined;
    const observer = new ResizeObserver(() => {
      const width = element.clientWidth;
      const height = element.clientHeight;
      if (!width || !height) return;
      setMapSize((current) =>
        Math.abs(width - current.width) > 8 || Math.abs(height - current.height) > 8
          ? { width, height }
          : current
      );
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [result]);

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

  const map = useMemo(
    () =>
      result ? computeMap(result.origin, result.rows, mapSize.width, mapSize.height) : null,
    [result, mapSize]
  );

  async function search(lat, lon, originNote = "", attempt = 0) {
    const seq = ++searchSeq.current;
    if (abortRef.current) abortRef.current.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setStatus({ text: "Finding skin doctors within " + SEARCH_RADIUS_KM + " km…", kind: "busy" });
    setLoading(true);
    setBusy(true);
    // A cold search asks a public map service first and can take several
    // seconds. Say which stage it is at instead of leaving one line spinning.
    const stageTimers = [
      setTimeout(() => {
        if (seq === searchSeq.current) {
          setStatus({ text: "Checking the live map data…", kind: "busy" });
        }
      }, 2500),
      setTimeout(() => {
        if (seq === searchSeq.current) {
          setStatus({ text: "The live map is slow — falling back to saved map data…", kind: "busy" });
        }
      }, 9000),
    ];
    try {
      const body = await clinics(lat, lon, SEARCH_RADIUS_KM, controller.signal);
      if (seq !== searchSeq.current) return;
      if (body && body.status === "unavailable") {
        setResult(null);
        setStatus({
          text: body.message || "The map data service is busy right now. Please try again in a minute.",
          kind: "err",
        });
        return;
      }
      // The map service being busy for a moment should not be the final
      // answer: one quiet retry after a few seconds, then whatever stands.
      if (body && body.status === "unconfirmed" && attempt === 0) {
        setStatus({ text: "The map service is busy — retrying once…", kind: "busy" });
        await new Promise((resolve) => setTimeout(resolve, 5000));
        if (seq !== searchSeq.current) return;
        return search(lat, lon, originNote, 1);
      }
      const rows = (body && body.clinics) || [];
      setResult({ body, rows, origin: { lat, lon } });
      if (rows.length) {
        const dermCount = rows.filter((c) => c.is_dermatology).length;
        setSub(
          originNote +
            (dermCount
              ? "Dermatologists first (" + dermCount + " of " + rows.length + "), then other skin clinics."
              : "Other skin clinics near you. No dermatologist was found in this radius.")
        );
        // The radius on screen is the one the API actually searched, never the
        // one the page asked for: a list with a 30 km clinic under a "10 km"
        // label is a false label.
        const answeredKm = typeof body.radius_km === "number" ? body.radius_km : SEARCH_RADIUS_KM;
        const fromSnapshot = rows.some((c) => c.from_snapshot);
        setStatus({
          text:
            "Within " +
            answeredKm +
            " km." +
            (fromSnapshot && body.data_snapshot
              ? " Some entries come from a bundled OSM snapshot (" +
                body.data_snapshot +
                "), not live."
              : ""),
          kind: "",
        });
      } else {
        // An empty list is only a fact about the area when a second source
        // agreed. When the confirming source failed, say so instead of
        // telling the visitor their area has no skin doctors.
        const searched = body && typeof body.radius_km === "number" ? body.radius_km : SEARCH_RADIUS_KM;
        const unconfirmed = !!(body && body.status === "unconfirmed");
        setStatus({
          text: unconfirmed
            ? body.message || "The live map data could not be checked, so this list may be incomplete."
            : "No skin doctors are listed within " + searched + " km of this spot.",
          kind: "err",
        });
      }
    } catch (err) {
      if (seq !== searchSeq.current || (err && err.name === "AbortError")) return;
      setResult(null);
      setStatus({ text: err.message || "Could not find clinics near you.", kind: "err" });
    } finally {
      stageTimers.forEach(clearTimeout);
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

  function onUseLocation() {
    if (!navigator.geolocation) {
      setStatus({
        text: "This browser cannot share a location. Search for a dermatologist near you instead.",
        kind: "err",
      });
      return;
    }
    setStatus({ text: "Finding skin doctors near you…", kind: "busy" });
    setLoading(true);
    setBusy(true);

    navigator.geolocation.getCurrentPosition(
      (position) => {
        const { latitude, longitude, accuracy } = position.coords;
        // A coarse fix (desktop IP location can be a whole city off) must
        // say so: distances are measured from wherever the browser thinks
        // the visitor is, and a silent ±20 km fix reads as "wrong clinics".
        const note =
          typeof accuracy === "number" && accuracy > 2000
            ? "Your browser's location is approximate (±" +
              Math.round(accuracy / 100) / 10 +
              " km), so distances may be off — type your area above for an exact centre. "
            : "";
        search(latitude, longitude, note);
      },
      () => {
        setLoading(false);
        setBusy(false);
        setStatus({
          text: "Location was not shared. Type a town or area above and search that instead.",
          kind: "err",
        });
        if (placeInputRef.current) placeInputRef.current.focus();
      },
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 }
    );
  }

  const rows = result ? result.rows : [];
  const body = result ? result.body : null;
  const searchedKm = body && typeof body.radius_km === "number" ? body.radius_km : SEARCH_RADIUS_KM;
  const unconfirmed = !!(body && body.status === "unconfirmed");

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
      <div className="clin-mapcol">
        <div className="map-wrap" data-reveal>
          {map ? (
            <div ref={mapRef} className="map" role="img" aria-label="Map of skin doctors near you">
              <div className="map-tiles">
                {map.tiles.map((tile) => (
                  <img
                    key={tile.key}
                    src={tile.src}
                    alt=""
                    loading="lazy"
                    width={TILE_SIZE}
                    height={TILE_SIZE}
                    style={{ left: tile.left, top: tile.top }}
                  />
                ))}
              </div>
              <div className="map-pins">
                <span
                  className="pin pin-you"
                  title="You are here"
                  style={{ left: map.you.left, top: map.you.top }}
                ></span>
                {map.pins.map((pin) => (
                  <span
                    key={pin.key}
                    className={`pin pin-clinic${pin.derm ? " pin-derm" : ""}`}
                    data-clinic={pin.number}
                    title={pin.title}
                    style={{ left: pin.left, top: pin.top }}
                  >
                    {pin.number}
                  </span>
                ))}
              </div>
              <p className="map-credit">© OpenStreetMap contributors</p>
            </div>
          ) : (
            <p className="map-prompt">
              Share your location, or type a town above, and the map fills in with the doctors
              closest to you.
            </p>
          )}
        </div>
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
              <h3>{unconfirmed ? "Could not check nearby" : "Nothing listed nearby"}</h3>
              <p>
                {unconfirmed
                  ? "The live map data behind this list could not be reached just now, so it may be missing skin clinics that exist within " +
                    searchedKm +
                    " km of this spot. Try again in a minute, or search the map directly."
                  : "OpenStreetMap, the map data behind this list, has no skin clinic registered within " +
                    searchedKm +
                    " km of this spot. That does not mean there are none: it means nobody has mapped them here yet."}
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
              const directions = safeDirectionsUrl(clinic.directions_url);
              const tagText = clinic.is_dermatology ? "Dermatologist" : clinic.category;
              const bits = [];
              if (typeof clinic.distance_km === "number") {
                bits.push(clinic.distance_km.toFixed(1) + " km away (straight line)");
              }
              if (clinic.address) bits.push(clinic.address);
              return (
                <div className="clinic" data-reveal data-pin={index + 1} key={index}>
                  <div>
                    <h3>{clinic.name || "Skin clinic"}</h3>
                    {tagText && (
                      <span className={clinic.is_dermatology ? "tag tag-derm" : "tag"}>{tagText}</span>
                    )}
                    <p className="meta">{bits.join(" — ") || "Nearby"}</p>
                    {clinic.phone && (
                      <p className="phone">
                        <a href={"tel:" + String(clinic.phone).replace(/[^+\d]/g, "")}>
                          {clinic.phone}
                        </a>
                      </p>
                    )}
                  </div>
                  {directions && (
                    <a className="dir" href={directions} target="_blank" rel="noopener">
                      Directions &rarr;
                    </a>
                  )}
                </div>
              );
            })}
        </div>
        {result && rows.length > 0 && (
          <p className="data-credit">
            {(body && body.attribution) || "© OpenStreetMap contributors, ODbL 1.0"}
            {body && body.source === "snapshot" ? (
              // A dated copy, not a live feed, and the page says so where the data is.
              body.data_snapshot
                ? " — bundled OSM snapshot from " + body.data_snapshot + ", not live"
                : " — bundled OSM snapshot, not live"
            ) : body && body.source === "geoapify" ? (
              <>
                {" — live via "}
                <a href="https://www.geoapify.com/" target="_blank" rel="noopener">
                  Geoapify
                </a>
              </>
            ) : body && body.source === "overpass" ? (
              " — live from OpenStreetMap"
            ) : null}
          </p>
        )}
      </div>
    </>
  );
}
