// Clinics: find skin doctors near the visitor and show them on a real map.
import { clinics } from "../api.js";
import { reveal } from "../motion.js";
import { setStatus } from "../ui.js";

export const className = "clin-grid";

export function render(root) {
  root.innerHTML = `
<div>
  <h1>Skin doctors<br>near you.</h1>
  <p class="clin-sub">Showing dermatologists first.</p>
  <button class="btn" id="use-location" type="button" style="margin-bottom:24px">Use my location</button>
  <p class="status hidden" id="clinic-status" role="status" aria-live="polite"></p>
  <div id="clinic-list"></div>
</div>
<div class="map-wrap" data-reveal>
  <iframe id="map-frame" class="map hidden" title="Map of skin doctors near you" loading="lazy" referrerpolicy="no-referrer"></iframe>
  <p class="map-prompt" id="map-prompt">Share your location and the map fills in with the doctors closest to you.</p>
</div>`;

  const list = root.querySelector("#clinic-list");
  const button = root.querySelector("#use-location");
  const statusEl = root.querySelector("#clinic-status");
  const mapFrame = root.querySelector("#map-frame");
  const mapPrompt = root.querySelector("#map-prompt");

  // OpenStreetMap's own embed: no key, no tracking script, and it shows the
  // visitor's actual area instead of a picture of one.
  function showMap(lat, lon) {
    const d = 0.02;
    const bbox = [lon - d, lat - d, lon + d, lat + d].join(",");
    mapFrame.src =
      "https://www.openstreetmap.org/export/embed.html?bbox=" +
      encodeURIComponent(bbox) +
      "&layer=mapnik&marker=" +
      encodeURIComponent(lat + "," + lon);
    mapFrame.classList.remove("hidden");
    if (mapPrompt) mapPrompt.classList.add("hidden");
    reveal(root);
  }

  function skeleton() {
    list.innerHTML = "";
    for (let i = 0; i < 3; i += 1) {
      const row = document.createElement("div");
      row.className = "skeleton";
      row.innerHTML = "<span></span><span></span><span></span>";
      list.appendChild(row);
    }
  }

  function renderRows(rows) {
    list.innerHTML = "";
    if (!rows.length) {
      setStatus(statusEl, "No skin doctors found nearby. Try a wider area.", "err");
      return;
    }
    rows.forEach((clinic) => {
      const card = document.createElement("div");
      card.className = "clinic";
      card.setAttribute("data-reveal", "");

      const body = document.createElement("div");
      const name = document.createElement("h3");
      name.textContent = clinic.name || "Skin clinic";
      body.appendChild(name);

      if (clinic.specialty) {
        const tag = document.createElement("span");
        tag.className = "tag";
        tag.textContent = clinic.specialty;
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
      list.appendChild(card);
    });
    setStatus(statusEl, "", "");
    reveal(root);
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
        showMap(latitude, longitude);
        try {
          const body = await clinics(latitude, longitude, 10);
          // "unavailable" means the map service is down, not that there are no
          // doctors here. Saying the wrong one sends a worried person away.
          if (body && body.status === "unavailable") {
            list.innerHTML = "";
            setStatus(
              statusEl,
              body.message || "The map data service is busy right now. Please try again in a minute.",
              "err"
            );
            return;
          }
          renderRows((body && body.clinics) || []);
        } catch (err) {
          list.innerHTML = "";
          setStatus(statusEl, err.message || "Could not find clinics near you.", "err");
        } finally {
          button.disabled = false;
        }
      },
      () => {
        list.innerHTML = "";
        setStatus(
          statusEl,
          "Location was not shared. Allow it in your browser, or search for a dermatologist near you.",
          "err"
        );
        button.disabled = false;
      },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 }
    );
  });
}
