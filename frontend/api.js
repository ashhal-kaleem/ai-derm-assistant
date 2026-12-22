// Thin wrapper around the DermAssist backend.
//
// Every call throws an ApiError carrying a message already written for a
// patient, so page code can show err.message directly.
(function () {
  "use strict";

  var config = window.DERMASSIST_CONFIG || {};
  var BASE = (config.apiBaseUrl || "").replace(/\/+$/, "");

  function ApiError(message, status, code) {
    this.name = "ApiError";
    this.message = message;
    this.status = status || 0;
    this.code = code || "";
  }
  ApiError.prototype = Object.create(Error.prototype);

  function assertConfigured() {
    if (!BASE || BASE.indexOf("__API_BASE_URL__") !== -1) {
      throw new ApiError(
        "The site is not connected to its backend yet. Please try again later.",
        0,
        "not_configured"
      );
    }
  }

  // The design shows Arm and Leg; the model was trained on the clinical names.
  var SITE_MAP = {
    arm: "upper extremity",
    leg: "lower extremity",
    face: "face",
    back: "back",
    chest: "chest",
  };

  function mapSite(label) {
    if (!label) return "";
    return SITE_MAP[String(label).trim().toLowerCase()] || "";
  }

  function readError(response) {
    return response
      .json()
      .catch(function () {
        return null;
      })
      .then(function (body) {
        var detail = body && body.detail;
        if (detail && typeof detail === "object" && detail.message) {
          return { message: detail.message, code: detail.code || "" };
        }
        if (typeof detail === "string") return { message: detail, code: "" };
        return { message: "", code: "" };
      });
  }

  function friendlyError(response, fallback) {
    if (response.status === 429) {
      return new ApiError(
        "Too many scans from this connection. Wait a minute and try again.",
        429,
        "rate_limited"
      );
    }
    if (response.status === 422) {
      return new ApiError(
        "That photo could not be analysed. Use good light, keep the spot in focus and fill most of the frame, then try again.",
        422,
        "quality"
      );
    }
    if (response.status === 413) {
      return new ApiError("That photo is too large. Please use a smaller one.", 413, "too_large");
    }
    if (response.status === 503) {
      return new ApiError(
        "The service is busy right now. Please try again in a minute.",
        503,
        "busy"
      );
    }
    return new ApiError(fallback || "Something went wrong. Please try again.", response.status);
  }

  // Shrinks a large photo in the browser so it fits the upload limit.
  function downscale(file, maxSide, quality) {
    if (typeof createImageBitmap !== "function") return Promise.resolve(file);
    return createImageBitmap(file, { imageOrientation: "from-image" })
      .then(function (bitmap) {
        var scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
        var canvas = document.createElement("canvas");
        canvas.width = Math.round(bitmap.width * scale);
        canvas.height = Math.round(bitmap.height * scale);
        canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        return new Promise(function (resolve) {
          canvas.toBlob(
            function (blob) {
              resolve(
                blob
                  ? new File([blob], "scan.jpg", { type: "image/jpeg" })
                  : file
              );
            },
            "image/jpeg",
            quality
          );
        });
      })
      .catch(function () {
        return file;
      });
  }

  function predict(file, options) {
    options = options || {};
    assertConfigured();

    var form = new FormData();
    form.append("file", file);
    form.append("save_to_cloud", "true");
    if (options.age) form.append("age", String(options.age));
    if (options.sex) form.append("sex", options.sex);
    var site = mapSite(options.site);
    if (site) form.append("anatomical_site", site);
    if (options.familyHistory === true) form.append("history_of_melanoma", "true");

    return fetch(BASE + "/predict", { method: "POST", body: form }).then(function (response) {
      if (!response.ok) {
        return readError(response).then(function (err) {
          throw friendlyError(response, err.message);
        });
      }
      return response.json();
    });
  }

  function report(prediction) {
    assertConfigured();
    return fetch(BASE + "/report", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prediction: prediction, history: [] }),
    }).then(function (response) {
      if (!response.ok) {
        return readError(response).then(function (err) {
          throw friendlyError(response, err.message || "The report could not be created.");
        });
      }
      return response.json();
    });
  }

  function clinics(lat, lon, radiusKm) {
    assertConfigured();
    var query =
      "?lat=" + encodeURIComponent(lat) + "&lon=" + encodeURIComponent(lon);
    if (radiusKm) query += "&radius_km=" + encodeURIComponent(radiusKm);
    return fetch(BASE + "/clinics" + query).then(function (response) {
      if (!response.ok) {
        return readError(response).then(function (err) {
          throw friendlyError(response, err.message || "Could not find clinics near you.");
        });
      }
      return response.json();
    });
  }

  window.DermassistApi = {
    ApiError: ApiError,
    downscale: downscale,
    predict: predict,
    report: report,
    clinics: clinics,
    mapSite: mapSite,
    isConfigured: function () {
      return Boolean(BASE) && BASE.indexOf("__API_BASE_URL__") === -1;
    },
  };
})();
