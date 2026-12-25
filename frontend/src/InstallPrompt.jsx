import { useEffect, useRef, useState } from "react";

// In-page install pill (owner request 2026-12-25: the browser-menu route
// is invisible to most visitors). Chrome/Edge fire beforeinstallprompt,
// which we capture so the pill can open the real install dialog. iOS
// Safari has no such event, so there (and whenever the event has not
// fired yet) the pill opens short manual steps instead. Hidden when the
// app is already installed/standalone, and for 14 days after dismissal.
const DISMISS_KEY = "dermassist-install-dismissed";
const DISMISS_MS = 14 * 24 * 60 * 60 * 1000;

function isStandalone() {
  return (
    window.matchMedia("(display-mode: standalone)").matches ||
    window.navigator.standalone === true
  );
}
function platform() {
  const ua = window.navigator.userAgent;
  if (/iphone|ipad|ipod/i.test(ua)) return "ios";
  if (/android/i.test(ua)) return "android";
  return "desktop";
}

const STEPS = {
  ios: [
    "Tap the Share button in Safari (square with an arrow).",
    "Scroll down and tap “Add to Home Screen”.",
    "Tap Add — DermAssist lands on your home screen.",
  ],
  android: [
    "Tap the ⋮ menu in Chrome.",
    "Tap “Install app” (or “Add to Home screen”).",
    "Confirm Install — DermAssist lands on your home screen.",
  ],
  desktop: [
    "Click the install icon in Chrome's address bar,",
    "or open the ⋮ menu and choose “Install DermAssist…”.",
  ],
};

export default function InstallPrompt() {
  const [visible, setVisible] = useState(false);
  const [showSteps, setShowSteps] = useState(false);
  const [canPrompt, setCanPrompt] = useState(false);
  const deferred = useRef(null);
  const plat = useRef("desktop");

  useEffect(() => {
    if (isStandalone()) return undefined;
    plat.current = platform();
    try {
      const dismissed = Number(window.localStorage.getItem(DISMISS_KEY) || 0);
      if (dismissed && Date.now() - dismissed < DISMISS_MS) return undefined;
    } catch {
      // Storage unavailable (private mode): still offer, just don't remember.
    }
    const onPrompt = (event) => {
      event.preventDefault();
      deferred.current = event;
      setCanPrompt(true);
    };
    const onInstalled = () => setVisible(false);
    window.addEventListener("beforeinstallprompt", onPrompt);
    window.addEventListener("appinstalled", onInstalled);
    const timer = window.setTimeout(() => setVisible(true), 1200);
    return () => {
      window.removeEventListener("beforeinstallprompt", onPrompt);
      window.removeEventListener("appinstalled", onInstalled);
      window.clearTimeout(timer);
    };
  }, []);

  if (!visible) return null;

  async function install() {
    if (deferred.current) {
      deferred.current.prompt();
      const choice = await deferred.current.userChoice.catch(() => null);
      deferred.current = null;
      setCanPrompt(false);
      if (choice && choice.outcome === "accepted") setVisible(false);
      else setShowSteps(true);
      return;
    }
    setShowSteps((open) => !open);
  }

  function dismiss() {
    setVisible(false);
    try {
      window.localStorage.setItem(DISMISS_KEY, String(Date.now()));
    } catch {
      // Nothing to remember into; the pill simply closes for this visit.
    }
  }

  return (
    <div className="install-pill-wrap">
      {showSteps && (
        <div className="install-steps" role="note">
          <strong>Install DermAssist</strong>
          <ol>
            {STEPS[plat.current].map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
          <span>Same website, full-screen from your home screen. Internet still needed for scans.</span>
        </div>
      )}
      <div className="install-pill">
        <img src="/icons/icon-192.png" alt="" width="38" height="38" />
        <button className="install-main" type="button" onClick={install}>
          <strong>{canPrompt ? "Install the app" : "Get the app"}</strong>
          <span>Full-screen from your home screen</span>
        </button>
        <button
          className="install-close"
          type="button"
          aria-label="Dismiss install prompt"
          onClick={dismiss}
        >
          ×
        </button>
      </div>
    </div>
  );
}
