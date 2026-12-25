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
