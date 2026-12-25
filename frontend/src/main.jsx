import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import "./css/tokens.css";
import "./css/base.css";
import "./css/pages.css";
import "./css/motion.css";

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <App />
  </StrictMode>
);

// Fade the inline boot splash (index.html) once React has painted.
requestAnimationFrame(() => {
  requestAnimationFrame(() => {
    const boot = document.getElementById("boot");
    if (!boot) return;
    boot.classList.add("boot-done");
    window.setTimeout(() => boot.remove(), 500);
  });
});

// Service worker: required for Chrome/Android to install the app
// full-screen instead of adding a browser-tab shortcut. Conservative
// by design (see public/sw.js): network-first navigations, hashed
// assets cache-first, API/photos/results never touched.
if (import.meta.env.PROD && "serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {
      // Installation is an enhancement; the site works without it.
    });
  });
}
