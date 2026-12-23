// Clinics: find skin doctors near the visitor and show them on a real map.
import { clinics, geocode } from "../api.js";
import { reveal } from "../motion.js";
import { setStatus } from "../ui.js";

export const className = "clin-grid";

// One radius, chosen for the user: 25 km, widened to 50 by the API when it finds
// nothing. There is no radius control, because every card already shows its own
// distance and the only thing worth choosing here is the place.
const SEARCH_RADIUS_KM = 25;

// Map geometry. Tiles come straight from OpenStreetMap, the same service the
// page used before: no key, no third-party script, and every clinic gets a pin.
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

export function render(root) {
  root.innerHTML = `
<div class="clin-head">
  <h1>Skin doctors<br>near you.</h1>
  <p class="clin-sub" id="clinic-sub">Dermatologists come first, then other skin clinics.</p>
  <button class="btn" id="use-location" type="button" style="margin-bottom:12px">Use my location</button>
  <form class="clin-place" id="place-form" autocomplete="off">
    <input id="place-input" type="search" name="q" placeholder="Or type a town or area" aria-label="Town or area">
    <button class="btn btn-quiet" type="submit" id="place-submit">Search</button>
  </form>
  <p class="status hidden" id="clinic-status" role="status" aria-live="polite"></p>
</div>
<div class="clin-mapcol">
  <div class="map-wrap" data-reveal>
    <div id="clinic-map" class="map hidden" role="img" aria-label="Map of skin doctors near you">
      <div class="map-tiles" id="map-tiles"></div>
      <div class="map-pins" id="map-pins"></div>
      <p class="map-credit">© OpenStreetMap contributors</p>
    </div>
    <p class="map-prompt" id="map-prompt">Share your location, or type a town above, and the map fills in with the doctors closest to you.</p>
  </div>
</div>
<div class="clin-listcol">
  <div id="clinic-list"></div>
  <p class="data-credit hidden" id="clinic-credit"></p>
</div>`;

  const list = root.querySelector("#clinic-list");
  const button = root.querySelector("#use-location");
  const statusEl = root.querySelector("#clinic-status");
  const mapEl = root.querySelector("#clinic-map");
  const tilesEl = root.querySelector("#map-tiles");
  const pinsEl = root.querySelector("#map-pins");
  const mapPrompt = root.querySelector("#map-prompt");
  const sub = root.querySelector("#clinic-sub");
  const credit = root.querySelector("#clinic-credit");
  const placeForm = root.querySelector("#place-form");
  const placeInput = root.querySelector("#place-input");
  const placeSubmit = root.querySelector("#place-submit");

  let lastPosition = null;
  let mapState = null;

  function drawMap(origin, rows) {
    // Unhide first: a display:none element measures zero, and the tiles would
    // then cover only the fallback height inside a taller box.
    mapEl.classList.remove("hidden");
    const width = mapEl.clientWidth || 640;
    const height = mapEl.clientHeight || 320;
    mapState = { origin, rows, width, height };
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
    const centreX = lonToWorldX(centreLon, zoom);
    const centreY = latToWorldY(centreLat, zoom);
    const originX = centreX - width / 2;
    const originY = centreY - height / 2;

    const firstTileX = Math.floor(originX / TILE_SIZE);
    const firstTileY = Math.floor(originY / TILE_SIZE);
    const lastTileX = Math.floor((originX + width) / TILE_SIZE);
    const lastTileY = Math.floor((originY + height) / TILE_SIZE);
    const maxTile = Math.pow(2, zoom);

    tilesEl.innerHTML = "";
    for (let x = firstTileX; x <= lastTileX; x += 1) {
      for (let y = firstTileY; y <= lastTileY; y += 1) {
        if (y < 0 || y >= maxTile) continue;
        const wrappedX = ((x % maxTile) + maxTile) % maxTile;
        const img = document.createElement("img");
        img.src = TILE_URL.replace("{z}", zoom).replace("{x}", wrappedX).replace("{y}", y);
        img.alt = "";
        img.loading = "lazy";
        img.width = TILE_SIZE;
        img.height = TILE_SIZE;
        img.style.left = x * TILE_SIZE - originX + "px";
        img.style.top = y * TILE_SIZE - originY + "px";
        tilesEl.appendChild(img);
      }
    }

    pinsEl.innerHTML = "";
    const you = document.createElement("span");
    you.className = "pin pin-you";
    you.title = "You are here";
    you.style.left = lonToWorldX(origin.lon, zoom) - originX + "px";
    you.style.top = latToWorldY(origin.lat, zoom) - originY + "px";
    pinsEl.appendChild(you);

    // One pin per clinic, always numbered to match the list. Two clinics a few
    // metres apart would land on the same pixel, so a pin that collides is
    // pushed out along a small spiral until it clears its neighbours. Numbering
    // stays 1..N: no merging, no renumbering, no unreadable stack.
    const placed = [];
    rows.forEach((clinic, index) => {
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

      const pin = document.createElement("span");
      pin.className = "pin pin-clinic" + (clinic.is_dermatology ? " pin-derm" : "");
      pin.textContent = String(index + 1);
      pin.dataset.clinic = String(index + 1);
      pin.title = index + 1 + ". " + (clinic.name || "Skin clinic");
      pin.style.left = x + "px";
      pin.style.top = y + "px";
      pinsEl.appendChild(pin);
    });

    if (mapPrompt) mapPrompt.classList.add("hidden");
    reveal(root);

  }

  // The box is sized by the grid, and it changes when the list grows, when the
  // fonts land and when the window resizes. Watch the element itself instead of
  // guessing when layout has settled: a stale measurement leaves bare
  // background beside the tiles and the map short of its column.
  const mapObserver = new ResizeObserver(() => {
    if (!mapState || !document.body.contains(mapEl)) return;
    const width = mapEl.clientWidth;
    const height = mapEl.clientHeight;
    const widthChanged = width && Math.abs(width - mapState.width) > 8;
    const heightChanged = height && Math.abs(height - mapState.height) > 8;
    if (widthChanged || heightChanged) drawMap(mapState.origin, mapState.rows);
  });
  mapObserver.observe(mapEl);

  function skeleton() {
    list.innerHTML = "";
    for (let i = 0; i < 3; i += 1) {
      const row = document.createElement("div");
      row.className = "skeleton";
      row.innerHTML = "<span></span><span></span><span></span>";
      list.appendChild(row);
    }
  }

  // The ODbL licence requires the attribution to travel with the data, so it is
  // printed under every result set, with Geoapify's required follow link.
  function showCredit(body) {
    if (!credit) return;
    const attribution = (body && body.attribution) || "© OpenStreetMap contributors, ODbL 1.0";
    credit.textContent = "";
    let suffix = "";
    if (body && body.source === "snapshot") {
      // A dated copy, not a live feed, and the page says so where the data is.
      suffix = body.data_snapshot
        ? " — bundled OSM snapshot from " + body.data_snapshot + ", not live"
        : " — bundled OSM snapshot, not live";
    } else if (body && body.source === "geoapify") {
      suffix = " — live via ";
    } else if (body && body.source === "overpass") {
      suffix = " — live from OpenStreetMap";
    }
    credit.append(attribution + suffix);
    if (body && body.source === "geoapify") {
      // Geoapify's free plan requires a follow link near the data it served.
      const link = document.createElement("a");
      link.href = "https://www.geoapify.com/";
      link.textContent = "Geoapify";
      link.target = "_blank";
      link.rel = "noopener";
      credit.append(link);
    }
    credit.classList.remove("hidden");
  }

  function renderRows(rows, body, origin) {
    list.innerHTML = "";
    if (!rows.length) {
      const searched = body && typeof body.radius_km === "number" ? body.radius_km : SEARCH_RADIUS_KM;
      // An empty list is only a fact about the area when a second source agreed.
      // When the confirming source failed, the page says so instead of telling
      // the visitor their area has no skin doctors.
      const unconfirmed = !!(body && body.status === "unconfirmed");
      setStatus(
        statusEl,
        unconfirmed
          ? body.message || "The live map data could not be checked, so this list may be incomplete."
          : "No skin doctors are listed within " + searched + " km of this spot.",
        "err"
      );

      // An empty list is a fact about the map data, not about the area. Say
      // which, and leave the visitor somewhere to go.
      const box = document.createElement("div");
      box.className = "clinic-empty";
      box.setAttribute("data-reveal", "");
      const heading = document.createElement("h3");
      heading.textContent = unconfirmed ? "Could not check nearby" : "Nothing listed nearby";
      const explain = document.createElement("p");
      explain.textContent = unconfirmed
        ? "The live map data behind this list could not be reached just now, so it may be missing skin clinics that exist within " +
          searched +
          " km of this spot. Try again in a minute, or search the map directly."
        : "OpenStreetMap, the map data behind this list, has no skin clinic registered within " +
          searched +
          " km of this spot. That does not mean there are none: it means nobody has mapped them here yet.";
      const link = document.createElement("a");
      link.className = "btn";
      link.href = mapsSearchUrl(origin);
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = "Search dermatologists on Google Maps";
      const hint = document.createElement("p");
      hint.className = "clinic-empty-hint";
      hint.textContent = "Opens Google Maps in a new tab, centred on where you searched.";
      box.append(heading, explain, link, hint);
      list.appendChild(box);
      reveal(root);
      return;
    }
    showCredit(body);
    const dermCount = rows.filter((c) => c.is_dermatology).length;
    sub.textContent = dermCount
      ? "Dermatologists first (" + dermCount + " of " + rows.length + "), then other skin clinics."
      : "Other skin clinics near you. No dermatologist was found in this radius.";

    rows.forEach((clinic, index) => {
      const card = document.createElement("div");
      card.className = "clinic";
      card.setAttribute("data-reveal", "");

      const body = document.createElement("div");
      const name = document.createElement("h3");
      name.textContent = clinic.name || "Skin clinic";
      body.appendChild(name);

      const tagText = clinic.is_dermatology ? "Dermatologist" : clinic.category;
      if (tagText) {
        const tag = document.createElement("span");
        tag.className = clinic.is_dermatology ? "tag tag-derm" : "tag";
        tag.textContent = tagText;
        body.appendChild(tag);
      }

      const meta = document.createElement("p");
      meta.className = "meta";
      const bits = [];
      if (typeof clinic.distance_km === "number") {
        bits.push(clinic.distance_km.toFixed(1) + " km");
      }
      if (clinic.address) bits.push(clinic.address);
      meta.textContent = bits.join(" — ") || "Nearby";
      body.appendChild(meta);

      if (clinic.phone) {
        const phone = document.createElement("p");
        phone.className = "phone";
        phone.textContent = clinic.phone;
        body.appendChild(phone);
      }
      card.appendChild(body);

      if (clinic.directions_url) {
        const dir = document.createElement("a");
        dir.className = "dir";
        dir.href = clinic.directions_url;
        dir.target = "_blank";
        dir.rel = "noopener";
        dir.textContent = "Directions →";
        card.appendChild(dir);
      }
      card.dataset.pin = String(index + 1);
      list.appendChild(card);
    });
    setStatus(statusEl, "", "");
    reveal(root);
  }

  async function search(lat, lon) {
    const km = SEARCH_RADIUS_KM;
    setStatus(statusEl, "Finding skin doctors within " + km + " km…", "busy");
    skeleton();
    button.disabled = true;
    try {
      const body = await clinics(lat, lon, km);
      if (body && body.status === "unavailable") {
        list.innerHTML = "";
        setStatus(
          statusEl,
          body.message || "The map data service is busy right now. Please try again in a minute.",
          "err"
        );
        return;
      }
      const rows = (body && body.clinics) || [];
      renderRows(rows, body, { lat, lon });
      drawMap({ lat, lon }, rows);
    } catch (err) {
      list.innerHTML = "";
      setStatus(statusEl, err.message || "Could not find clinics near you.", "err");
    } finally {
      button.disabled = false;
    }
  }

  // A typed place goes through the same search path as a shared location, so a
  // refused permission leaves the page working.
  if (placeForm) {
    placeForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const query = (placeInput.value || "").trim();
      if (query.length < 2) {
        setStatus(statusEl, "Type a town or area, for example Nagpur.", "err");
        return;
      }
      placeSubmit.disabled = true;
      setStatus(statusEl, "Looking up " + query + "…", "busy");
      try {
        const place = await geocode(query);
        lastPosition = { lat: place.lat, lon: place.lon };
        sub.textContent = "Skin doctors near " + place.label + ".";
        await search(place.lat, place.lon);
      } catch (err) {
        setStatus(statusEl, err.message || "Could not find that place.", "err");
      } finally {
        placeSubmit.disabled = false;
      }
    });
  }

  button.addEventListener("click", () => {
    if (!navigator.geolocation) {
      setStatus(
        statusEl,
        "This browser cannot share a location. Search for a dermatologist near you instead.",
        "err"
      );
      return;
    }
    setStatus(statusEl, "Finding skin doctors near you…", "busy");
    skeleton();
    button.disabled = true;

    navigator.geolocation.getCurrentPosition(
      async (position) => {
        const { latitude, longitude } = position.coords;
        lastPosition = { lat: latitude, lon: longitude };
        // Awaited, and its failure shown. Left unawaited, an error inside the
        // search became an unhandled rejection: the page kept the "Finding skin
        // doctors near you" line and the skeleton rows and never said why.
        try {
          await search(latitude, longitude);
        } catch (err) {
          list.innerHTML = "";
          setStatus(statusEl, err.message || "Could not search around your location.", "err");
        } finally {
          button.disabled = false;
        }
      },
      () => {
        list.innerHTML = "";
        setStatus(
          statusEl,
          "Location was not shared. Type a town or area above and search that instead.",
          "err"
        );
        button.disabled = false;
        if (placeInput) placeInput.focus();
      },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 }
    );
  });
}
