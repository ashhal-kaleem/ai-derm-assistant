import { useEffect, useRef, useState } from "react";
import { downscale, predict, warmup } from "../api.js";
import { getScan, setScan } from "../state.js";
import { startProgress, dotGrid } from "../motion.js";

const MAX_BYTES = 4 * 1024 * 1024;

// The two- and three-way toggles. Nothing is selected until the visitor
// chooses: these fields are optional model inputs, so a pre-filled answer
// would send data the visitor never gave.
function Segments({ id, options, value, onChange }) {
  return (
    <div className={`seg seg${options.length}`} id={id} role="group">
      {options.map((option) => (
        <button
          key={option}
          type="button"
          className={value === option ? "on" : undefined}
          aria-pressed={value === option}
          onClick={() => onChange(value === option ? "" : option)}
        >
          {option}
        </button>
      ))}
    </div>
  );
}

export default function Scan({ navigate }) {
  const [selected, setSelected] = useState(null);
  const [previewUrl, setPreviewUrl] = useState(null);
  const [age, setAge] = useState("");
  const [sex, setSex] = useState("");
  const [site, setSite] = useState("Select body part");
  const [family, setFamily] = useState("");
  const [status, setStatus] = useState({ text: "", kind: "" });
  const [analyzing, setAnalyzing] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [cameraOpen, setCameraOpen] = useState(false);
  const [cameraStarting, setCameraStarting] = useState(false);
  const [cameraError, setCameraError] = useState("");
  const [facingMode, setFacingMode] = useState("environment");
  const [hasMultipleCameras, setHasMultipleCameras] = useState(false);

  const cameraRef = useRef(null);
  const galleryRef = useRef(null);
  const videoRef = useRef(null);
  const streamRef = useRef(null);
  const cameraRequestRef = useRef(0);
  const progressRef = useRef(null);
  const dropRef = useRef(null);
  const previewUrlRef = useRef(null);
  const aliveRef = useRef(true);
  const abortRef = useRef(null);

  // The drop target's dot grid follows the pointer across it. Nothing runs on
  // a touch screen or under reduced motion; the grid itself still shows.
  useEffect(() => dotGrid(dropRef.current), []);

  useEffect(() => {
    aliveRef.current = true;
    warmup();
    return () => {
      aliveRef.current = false;
      // Leaving mid-scan cancels the request instead of yanking the visitor
      // to /result whenever it eventually finishes.
      if (abortRef.current) abortRef.current.abort();
    };
  }, []);

  function stopCameraStream() {
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    }
    if (videoRef.current) videoRef.current.srcObject = null;
  }

  function closeCamera() {
    cameraRequestRef.current += 1;
    stopCameraStream();
    setCameraOpen(false);
    setCameraStarting(false);
    setCameraError("");
  }

  async function startCamera(mode) {
    const request = ++cameraRequestRef.current;
    stopCameraStream();
    setCameraStarting(true);
    setCameraError("");

    try {
      let stream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          video: {
            facingMode: { ideal: mode },
            width: { ideal: 1920 },
            height: { ideal: 1080 },
          },
          audio: false,
        });
      } catch (error) {
        if (error && (error.name === "NotAllowedError" || error.name === "SecurityError")) {
          throw error;
        }
        // Some laptops reject facingMode/resolution constraints. The old
        // frontend retried with any available camera; keep that behaviour.
        stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
      }

      if (request !== cameraRequestRef.current) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }

      streamRef.current = stream;
      if (videoRef.current) {
        videoRef.current.srcObject = stream;
        await videoRef.current.play().catch(() => {});
      }

      try {
        const devices = await navigator.mediaDevices.enumerateDevices();
        if (request === cameraRequestRef.current) {
          setHasMultipleCameras(devices.filter((device) => device.kind === "videoinput").length > 1);
        }
      } catch {
        // Camera switching is optional; the live preview is already running.
      }
    } catch (error) {
      if (request !== cameraRequestRef.current) return;
      setCameraError(
        error && (error.name === "NotAllowedError" || error.name === "SecurityError")
          ? "Camera permission was blocked. Allow camera access in your browser's site settings, then try again."
          : error && (error.name === "NotFoundError" || error.name === "OverconstrainedError")
            ? "No camera was found on this device."
            : error && error.name === "NotReadableError"
              ? "The camera is being used by another app. Close it and try again."
              : "Couldn't open the camera."
      );
    } finally {
      if (request === cameraRequestRef.current) setCameraStarting(false);
    }
  }

  function openCamera() {
    // `capture="environment"` alone is only a hint: desktop browsers ignore
    // it and open the file/gallery picker. The old frontend used the live
    // device camera through getUserMedia, so restore that as the primary
    // path and keep the native capture input only as a fallback.
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.isSecureContext) {
      if (cameraRef.current) cameraRef.current.click();
      return;
    }
    setCameraError("");
    setCameraOpen(true);
  }

  useEffect(() => {
    if (cameraOpen) startCamera(facingMode);
    // startCamera is intentionally driven by the modal/facing-mode state.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cameraOpen, facingMode]);

  useEffect(() => {
    if (!cameraOpen) return undefined;
    const onKeyDown = (event) => {
      if (event.key === "Escape") closeCamera();
    };
    window.addEventListener("keydown", onKeyDown);
    // The camera is a fixed full-viewport portion: lock page scroll
    // behind it so the frame and shutter never move.
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = previousOverflow;
    };
    // closeCamera only touches refs and state setters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cameraOpen]);

  useEffect(
    () => () => {
      cameraRequestRef.current += 1;
      if (streamRef.current) {
        streamRef.current.getTracks().forEach((track) => track.stop());
      }
    },
    []
  );

  function takeCameraPhoto() {
    const video = videoRef.current;
    if (!video || !video.videoWidth || !video.videoHeight) return;

    // Crop to the visible frame ratio (object-fit: cover preview), so
    // the captured photo is exactly the portion the visitor framed,
    // not the wider/taller native sensor area outside the preview.
    const frame = video.parentElement;
    const targetRatio =
      frame && frame.clientHeight ? frame.clientWidth / frame.clientHeight : 4 / 3;
    const sourceRatio = video.videoWidth / video.videoHeight;
    let cropWidth = video.videoWidth;
    let cropHeight = video.videoHeight;
    if (sourceRatio > targetRatio) cropWidth = Math.round(video.videoHeight * targetRatio);
    else cropHeight = Math.round(video.videoWidth / targetRatio);
    const cropX = Math.round((video.videoWidth - cropWidth) / 2);
    const cropY = Math.round((video.videoHeight - cropHeight) / 2);

    const canvas = document.createElement("canvas");
    canvas.width = cropWidth;
    canvas.height = cropHeight;
    const context = canvas.getContext("2d");
    if (!context) return;
    if (facingMode === "user") {
      context.translate(canvas.width, 0);
      context.scale(-1, 1);
    }
    context.drawImage(video, cropX, cropY, cropWidth, cropHeight, 0, 0, canvas.width, canvas.height);
    canvas.toBlob(
      (blob) => {
        if (!blob) {
          setCameraError("Couldn't capture that photo. Please try again.");
          return;
        }
        showFile(new File([blob], "camera-" + Date.now() + ".jpg", { type: "image/jpeg" }));
        closeCamera();
      },
      "image/jpeg",
      0.92
    );
  }

  function showFile(file) {
    if (!file) return;
    if (!file.type.startsWith("image/")) {
      setStatus({ text: "That file is not an image. Choose a photo.", kind: "err" });
      return;
    }
    const previous = previewUrlRef.current;
    if (previous && previous !== (getScan() && getScan().photo)) {
      URL.revokeObjectURL(previous);
    }
    const url = URL.createObjectURL(file);
    previewUrlRef.current = url;
    setSelected(file);
    setPreviewUrl(url);
    setStatus({ text: "", kind: "" });
  }

  async function analyze() {
    if (!selected || analyzing) return;

    const rawAge = age.trim();
    const ageValue = rawAge ? Number(rawAge) : null;
    if (rawAge && (!Number.isInteger(ageValue) || ageValue < 1 || ageValue > 120)) {
      setStatus({
        text: "Age must be a whole number between 1 and 120, or left empty.",
        kind: "err",
      });
      return;
    }

    setAnalyzing(true);
    setStatus({
      text: "Analysing the photo and preparing the heatmap. This usually takes 15-30 seconds; the first scan after a quiet period can take longer while the service wakes up.",
      kind: "busy",
    });
    const stopProgress = startProgress(progressRef.current);

    // A request that never comes back would leave the page saying "Analysing"
    // forever, so give up after 120 s and hand the button back. The budget
    // covers the inference worker waking from idle (~1 min on the free
    // host) plus the prediction itself; warm scans take seconds.
    const controller = new AbortController();
    abortRef.current = controller;
    const giveUp = setTimeout(() => controller.abort(), 120000);

    try {
      // Always shrink to 1024px before upload: the model resizes to 448
      // anyway, and a full-resolution phone photo is megabytes of upload
      // and decode time for zero prediction benefit.
      let file = await downscale(selected, 1024, 0.88);
      if (file.size > MAX_BYTES) {
        // One gentler pass for photos that are still over the limit, rather
        // than sending them to a certain 413.
        file = await downscale(file, 1024, 0.8);
      }
      const options = {
        age: ageValue,
        sex: sex ? sex.toLowerCase() : "",
        site,
        familyHistory: family === "Yes" ? true : family === "No" ? false : null,
      };
      const result = await predict(file, options, controller.signal);
      if (!aliveRef.current) return;
      // Keep the uploaded file and options so the result page can fetch
      // the heatmap (and, for the PDF, the summary) after showing the
      // prediction. In memory only, like the rest of the scan state.
      setScan({ result, photo: previewUrlRef.current, file, options });
      navigate("/result");
    } catch (err) {
      if (!aliveRef.current) return;
      const timedOut = err && err.name === "AbortError";
      setStatus({
        text: timedOut
          ? "The scan took too long. Please try again."
          : err.message || "Something went wrong.",
        kind: "err",
      });
    } finally {
      clearTimeout(giveUp);
      stopProgress();
      if (aliveRef.current) setAnalyzing(false);
    }
  }

  return (
    <>
      <div>
        <h1>Photograph the spot.</h1>
        <p className="scan-sub">Good light, in focus, the spot filling most of the frame.</p>
        <div
          className={`drop${dragOver ? " over" : ""}${analyzing ? " analyzing" : ""}`}
          id="drop"
          ref={dropRef}
          onDragOver={(event) => {
            event.preventDefault();
            setDragOver(true);
          }}
          onDragEnter={(event) => {
            event.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={(event) => {
            event.preventDefault();
            setDragOver(false);
          }}
          onDrop={(event) => {
            event.preventDefault();
            setDragOver(false);
            showFile(event.dataTransfer && event.dataTransfer.files[0]);
          }}
        >
          {!previewUrl && <div className="drop-grid" aria-hidden="true" />}
          {!previewUrl && (
            <span id="drop-placeholder">
              <svg
                width="130"
                height="100"
                viewBox="0 0 130 100"
                fill="none"
                stroke="#111"
                strokeWidth="3"
                aria-hidden="true"
              >
                <path d="M8 28h24l10-14h46l10 14h24v64H8z" strokeLinejoin="round" />
                <circle cx="65" cy="60" r="24" />
                <line x1="108" y1="42" x2="118" y2="42" />
              </svg>
            </span>
          )}
          {previewUrl && <img id="preview" src={previewUrl} alt="The photo you chose" />}
        </div>
        <input
          type="file"
          ref={cameraRef}
          accept="image/*"
          capture="environment"
          className="hidden"
          onChange={(event) => {
            showFile(event.target.files && event.target.files[0]);
            event.target.value = "";
          }}
        />
        <input
          type="file"
          ref={galleryRef}
          accept="image/*"
          className="hidden"
          onChange={(event) => {
            showFile(event.target.files && event.target.files[0]);
            event.target.value = "";
          }}
        />
        <div className="scan-btns">
          <button className="btn" type="button" onClick={openCamera}>
            Take photo
          </button>
          <button className="btn light" type="button" onClick={() => galleryRef.current.click()}>
            Choose from gallery
          </button>
        </div>
        {cameraOpen && (
          <div className="camera-modal" role="dialog" aria-modal="true" aria-label="Device camera">
            <button
              className="camera-close"
              type="button"
              onClick={closeCamera}
              aria-label="Close camera"
            >
              ×
            </button>
            <div className="camera-frame">
              <video
                ref={videoRef}
                className={facingMode === "user" ? "camera-video mirrored" : "camera-video"}
                playsInline
                muted
                autoPlay
              />
              {cameraStarting && <p className="camera-message">Opening camera…</p>}
              {cameraError && (
                <div className="camera-message camera-error">
                  <p>{cameraError}</p>
                  <div className="camera-error-actions">
                    <button className="btn" type="button" onClick={() => startCamera(facingMode)}>
                      Try again
                    </button>
                    <button
                      className="btn light"
                      type="button"
                      onClick={() => {
                        closeCamera();
                        if (galleryRef.current) galleryRef.current.click();
                      }}
                    >
                      Choose from gallery
                    </button>
                  </div>
                </div>
              )}
            </div>
            {!cameraError && (
              <div className="camera-controls">
                {hasMultipleCameras ? (
                  <button
                    className="camera-switch"
                    type="button"
                    onClick={() =>
                      setFacingMode((mode) => (mode === "user" ? "environment" : "user"))
                    }
                    aria-label="Switch camera"
                  >
                    Switch
                  </button>
                ) : (
                  <span className="camera-control-spacer" />
                )}
                <button
                  className="camera-shutter"
                  type="button"
                  onClick={takeCameraPhoto}
                  disabled={cameraStarting}
                  aria-label="Take photo"
                />
                <span className="camera-control-spacer" />
              </div>
            )}
            <p className="camera-hint">Hold the camera close to the skin area in good light.</p>
          </div>
        )}
      </div>
      <div>
        <p className="opt">ABOUT YOU (OPTIONAL)</p>
        <div className="field">
          <label htmlFor="age">Age</label>
          <input
            type="number"
            id="age"
            min="1"
            max="120"
            inputMode="numeric"
            placeholder="Optional"
            value={age}
            onChange={(event) => setAge(event.target.value)}
          />
        </div>
        <div className="field">
          <label>Sex</label>
          <Segments id="sex" options={["Male", "Female", "Other"]} value={sex} onChange={setSex} />
        </div>
        <div className="field">
          <label htmlFor="site">Where is the spot?</label>
          <select id="site" value={site} onChange={(event) => setSite(event.target.value)}>
            <option>Select body part</option>
            <option>Arm</option>
            <option>Leg</option>
            <option>Face</option>
            <option>Back</option>
            <option>Chest</option>
          </select>
        </div>
        <div className="field">
          <label>Has anyone in your family had melanoma?</label>
          <Segments id="family" options={["Yes", "No"]} value={family} onChange={setFamily} />
        </div>
        <p className="note">This is guidance, not a diagnosis. Your photo is stored securely for analysis.</p>
        <button className="btn analyze" type="button" disabled={!selected || analyzing} onClick={analyze}>
          Analyze
        </button>
        <p
          className={`status${status.kind ? " " + status.kind : ""}${status.text ? "" : " hidden"}`}
          role="status"
          aria-live="polite"
        >
          {status.text}
        </p>
        <div className="progress hidden" ref={progressRef} aria-hidden="true">
          <span></span>
        </div>
      </div>
    </>
  );
}
