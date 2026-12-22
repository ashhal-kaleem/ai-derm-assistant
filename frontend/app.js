// Page logic for the DermAssist static site.
//
// Plain script, no framework: each page calls the one entry point it needs.
(function () {
  "use strict";

  var Api = window.DermassistApi;
  var RESULT_KEY = "dermassist.result.v1";

  var CLASS_PLAIN = {
    nv: "Common mole",
    mel: "Melanoma",
    bcc: "Basal cell carcinoma",
    akiec: "Actinic keratosis",
    bkl: "Seborrheic keratosis",
    df: "Dermatofibroma",
    vasc: "Blood vessel spot",
  };

  var CLASS_MEANING = {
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

  var TIER = {
    green: { heading: "Looks benign", swatch: "#4b7f52" },
    yellow: { heading: "Keep an eye on it", swatch: "#b8873b" },
    red: { heading: "See a doctor soon", swatch: "#a33a2f" },
  };

  function surety(confidence) {
    if (confidence >= 0.9) return "The AI is very sure.";
    if (confidence >= 0.75) return "The AI is fairly sure.";
    if (confidence >= 0.6) return "The AI is not fully sure.";
    return "The AI is unsure about this one.";
  }

  function setStatus(el, text, kind) {
    if (!el) return;
    el.textContent = text || "";
    el.className = "status" + (kind ? " " + kind : "") + (text ? "" : " hidden");
  }

  // ---------------------------------------------------------------- scan page

  function initScan() {
    var preview = document.getElementById("preview");
    var placeholder = document.getElementById("drop-placeholder");
    var cameraInput = document.getElementById("camera-input");
    var galleryInput = document.getElementById("gallery-input");
    var analyzeBtn = document.getElementById("analyze");
    var status = document.getElementById("scan-status");
    var ageInput = document.getElementById("age");
    var siteSelect = document.getElementById("site");
    var sexGroup = document.getElementById("sex");
    var familyGroup = document.getElementById("family");

    var selected = null;

    function chosen(group) {
      if (!group) return "";
      var on = group.querySelector("button.on");
      return on ? on.textContent.trim() : "";
    }

    function showFile(file) {
      if (!file) return;
      if (!/^image\//.test(file.type)) {
        setStatus(status, "That file is not an image. Choose a photo.", "err");
        return;
      }
      selected = file;
      var url = URL.createObjectURL(file);
      preview.src = url;
      preview.classList.remove("hidden");
      if (placeholder) placeholder.classList.add("hidden");
      setStatus(status, "", "");
      analyzeBtn.disabled = false;
    }

    document.getElementById("btn-camera").addEventListener("click", function () {
      cameraInput.click();
    });
    document.getElementById("btn-gallery").addEventListener("click", function () {
      galleryInput.click();
    });
    [cameraInput, galleryInput].forEach(function (input) {
      input.addEventListener("change", function () {
        showFile(input.files && input.files[0]);
      });
    });

    // Dropping a file onto the dashed box is the obvious thing to try.
    var drop = document.getElementById("drop");
    ["dragover", "dragenter"].forEach(function (name) {
      drop.addEventListener(name, function (event) {
        event.preventDefault();
        drop.classList.add("over");
      });
    });
    ["dragleave", "drop"].forEach(function (name) {
      drop.addEventListener(name, function (event) {
        event.preventDefault();
        drop.classList.remove("over");
      });
    });
    drop.addEventListener("drop", function (event) {
      showFile(event.dataTransfer && event.dataTransfer.files[0]);
    });

    analyzeBtn.addEventListener("click", function () {
      if (!selected || analyzeBtn.disabled) return;
      analyzeBtn.disabled = true;
      setStatus(status, "Analysing the photo. This usually takes about 15 seconds.", "busy");
      var drop = document.getElementById("drop");
      if (drop) drop.classList.add("analyzing");
      var stopProgress = window.DermassistProgress
        ? window.DermassistProgress.start(document.getElementById("progress"))
        : function () {};
      var finish = function () {
        stopProgress();
        if (drop) drop.classList.remove("analyzing");
      };

      var rawAge = ageInput.value.trim();
      var age = rawAge ? parseInt(rawAge, 10) : null;
      if (rawAge && (isNaN(age) || age < 1 || age > 120)) {
        finish();
        setStatus(status, "Age must be a number between 1 and 120, or left empty.", "err");
        analyzeBtn.disabled = false;
        return;
      }

      var options = {
        age: age,
        sex: (chosen(sexGroup) || "").toLowerCase(),
        site: siteSelect.value,
        familyHistory: chosen(familyGroup) === "Yes",
      };

      var MAX = 4 * 1024 * 1024;
      var ready = selected.size > MAX ? Api.downscale(selected, 1600, 0.9) : Promise.resolve(selected);

      ready
        .then(function (file) {
          return Api.predict(file, options);
        })
        .then(function (result) {
          try {
            sessionStorage.setItem(
              RESULT_KEY,
              JSON.stringify({ result: result, photo: preview.src })
            );
          } catch (err) {
            // Photo can be large; the result alone is what matters.
            sessionStorage.setItem(RESULT_KEY, JSON.stringify({ result: result }));
          }
          window.location.href = "result.html";
        })
        .catch(function (err) {
          finish();
          setStatus(status, err && err.message ? err.message : "Something went wrong.", "err");
          analyzeBtn.disabled = false;
        });
    });
  }

  // -------------------------------------------------------------- result page

  function initResult() {
    var raw = sessionStorage.getItem(RESULT_KEY);
    if (!raw) {
      window.location.replace("scan.html");
      return;
    }

    var stored;
    try {
      stored = JSON.parse(raw);
    } catch (err) {
      window.location.replace("scan.html");
      return;
    }

    var result = stored.result || {};
    var tier = TIER[result.risk_level] || TIER.yellow;
    var plain = CLASS_PLAIN[result.predicted_class] || result.class_name || "this lesion";

    document.getElementById("tier-heading").textContent = tier.heading;
    document.getElementById("tier-swatch").style.background = tier.swatch;
    document.getElementById("result-sub").textContent =
      "Most likely: " + plain + ". " + surety(result.confidence || 0);

    var photo = document.getElementById("result-photo");
    if (stored.photo) {
      photo.src = stored.photo;
      photo.classList.remove("hidden");
    }

    var heat = document.getElementById("result-heat");
    if (result.heatmap_b64) {
      heat.src = result.heatmap_b64;
      heat.classList.remove("hidden");
    }

    var meaning = document.getElementById("meaning");
    meaning.innerHTML = "";
    var heading = document.createElement("h3");
    heading.textContent = "What this means";
    meaning.appendChild(heading);
    (CLASS_MEANING[result.predicted_class] || [
      "The model could not describe this lesion in plain terms.",
      "A dermatologist should look at it.",
    ]).forEach(function (line) {
      var p = document.createElement("p");
      p.textContent = line;
      meaning.appendChild(p);
    });

    var status = document.getElementById("result-status");
    document.getElementById("download-pdf").addEventListener("click", function (event) {
      event.preventDefault();
      setStatus(status, "Preparing the report…", "busy");
      Api.report(result)
        .then(function (body) {
          var bytes = atob(body.pdf_b64);
          var buffer = new Uint8Array(bytes.length);
          for (var i = 0; i < bytes.length; i += 1) buffer[i] = bytes.charCodeAt(i);
          var blob = new Blob([buffer], { type: "application/pdf" });
          var url = URL.createObjectURL(blob);
          var link = document.createElement("a");
          link.href = url;
          link.download = "dermassist-report.pdf";
          document.body.appendChild(link);
          link.click();
          document.body.removeChild(link);
          setTimeout(function () {
            URL.revokeObjectURL(url);
          }, 10000);
          setStatus(status, "Report downloaded.", "ok");
        })
        .catch(function (err) {
          setStatus(status, err.message || "The report could not be created.", "err");
        });
    });
  }

  // ------------------------------------------------------------- clinics page

  function initClinics() {
    var list = document.getElementById("clinic-list");
    var button = document.getElementById("use-location");
    var status = document.getElementById("clinic-status");

    function skeleton() {
      list.innerHTML = "";
      for (var i = 0; i < 3; i += 1) {
        var row = document.createElement("div");
        row.className = "skeleton";
        row.innerHTML = "<span></span><span></span><span></span>";
        list.appendChild(row);
      }
    }

    function render(clinics) {
      list.innerHTML = "";
      if (!clinics.length) {
        setStatus(status, "No skin doctors found nearby. Try a wider area.", "err");
        return;
      }
      clinics.forEach(function (clinic) {
        var card = document.createElement("div");
        card.className = "clinic";

        var body = document.createElement("div");
        var name = document.createElement("h3");
        name.textContent = clinic.name || "Skin clinic";
        body.appendChild(name);

        if (clinic.specialty) {
          var tag = document.createElement("span");
          tag.className = "tag";
          tag.textContent = clinic.specialty;
          body.appendChild(tag);
        }

        var meta = document.createElement("p");
        meta.className = "meta";
        var bits = [];
        if (typeof clinic.distance_km === "number") bits.push(clinic.distance_km.toFixed(1) + " km");
        if (clinic.address) bits.push(clinic.address);
        meta.textContent = bits.join(" — ") || "Nearby";
        body.appendChild(meta);

        if (clinic.phone) {
          var phone = document.createElement("p");
          phone.className = "phone";
          phone.textContent = clinic.phone;
          body.appendChild(phone);
        }

        card.appendChild(body);

        if (clinic.directions_url) {
          var dir = document.createElement("a");
          dir.className = "dir";
          dir.href = clinic.directions_url;
          dir.target = "_blank";
          dir.rel = "noopener";
          dir.textContent = "Directions →";
          card.appendChild(dir);
        }

        card.setAttribute("data-reveal", "");
        card.style.setProperty("--d", String(list.children.length));
        list.appendChild(card);
      });
      setStatus(status, "", "");
    }

    button.addEventListener("click", function () {
      if (!navigator.geolocation) {
        setStatus(status, "This browser cannot share a location. Search for a dermatologist near you instead.", "err");
        return;
      }
      setStatus(status, "Finding skin doctors near you…", "busy");
      skeleton();
      button.disabled = true;
      navigator.geolocation.getCurrentPosition(
        function (position) {
          Api.clinics(position.coords.latitude, position.coords.longitude, 10)
            .then(function (body) {
              render((body && body.clinics) || []);
              button.disabled = false;
            })
            .catch(function (err) {
              list.innerHTML = "";
              setStatus(status, err.message || "Could not find clinics near you.", "err");
              button.disabled = false;
            });
        },
        function () {
          setStatus(
            status,
            "Location was not shared. Allow it in your browser, or search for a dermatologist near you.",
            "err"
          );
          button.disabled = false;
        },
        { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 }
      );
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    var page = document.body.getAttribute("data-page");
    if (page === "scan") initScan();
    else if (page === "result") initResult();
    else if (page === "clinics") initClinics();
  });
})();
