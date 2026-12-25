import { useCallback, useEffect, useRef, useState } from "react";
import { API_CONFIGURED } from "./config.js";
import { reveal } from "./motion.js";
import Home from "./views/Home.jsx";
import Scan from "./views/Scan.jsx";
import Result from "./views/Result.jsx";
import Clinics from "./views/Clinics.jsx";
import About from "./views/About.jsx";
import InstallPrompt from "./InstallPrompt.jsx";

// The same five routes the static site had, with the same titles, nav
// highlighting and <main> classes, so the existing CSS applies unchanged.
// No router library: five routes and one redirect do not need one.
const ROUTES = {
  "/": { title: "DermAssist — a second look at your skin", nav: "home", className: "", View: Home },
  "/scan": { title: "Scan — DermAssist", nav: "scan", className: "scan-grid", View: Scan },
  "/result": { title: "Result — DermAssist", nav: "scan", className: "", View: Result },
  "/clinics": { title: "Clinics — DermAssist", nav: "clinics", className: "clin-grid", View: Clinics },
  "/about": { title: "About — DermAssist", nav: "about", className: "", View: About },
};

function normalise(path) {
  if (!path) return "/";
  const trimmed = path.replace(/\/+$/, "");
  return trimmed === "" ? "/" : trimmed;
}

export default function App() {
  const [path, setPath] = useState(() => normalise(window.location.pathname));
  const mainRef = useRef(null);
  const route = ROUTES[path] || ROUTES["/"];
  const { View } = route;

  const navigate = useCallback((next, options = {}) => {
    const target = normalise(next);
    setPath((current) => {
      if (target === current && !options.force) return current;
      if (options.replace) window.history.replaceState({ path: target }, "", target);
      else window.history.pushState({ path: target }, "", target);
      return target;
    });
  }, []);

  useEffect(() => {
    const onPopState = () => setPath(normalise(window.location.pathname));
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  // Internal links stay plain <a href="/scan"> in the views; intercept them
  // here so navigation does not reload the page. Modified clicks, new-tab
  // links, downloads and external URLs keep their native behaviour.
  useEffect(() => {
    const onClick = (event) => {
      if (event.defaultPrevented || event.button !== 0) return;
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const anchor = event.target.closest && event.target.closest("a[href]");
      if (!anchor) return;
      if (anchor.target && anchor.target !== "_self") return;
      if (anchor.hasAttribute("download")) return;
      const href = anchor.getAttribute("href");
      if (!href || href.startsWith("#") || href.startsWith("http") || href.startsWith("mailto:") || href.startsWith("tel:")) {
        return;
      }
      event.preventDefault();
      navigate(href);
    };
    document.addEventListener("click", onClick);
    return () => document.removeEventListener("click", onClick);
  }, [navigate]);

  useEffect(() => {
    document.title = route.title;
    window.scrollTo(0, 0);
    // Every view's [data-reveal] nodes are staggered here, so no view has to
    // remember to do it. Content added later staggers itself.
    if (mainRef.current) reveal(mainRef.current);
  }, [path, route.title]);

  return (
    <div className="page">
      <header>
        <a className="logo" href="/" aria-label="DermAssist — back to home" title="Home">
          DermAssist
        </a>
        <nav aria-label="Main">
          <a href="/" className={route.nav === "home" ? "active" : undefined}>
            Home
          </a>
          <a href="/scan" className={route.nav === "scan" ? "active" : undefined}>
            Scan
          </a>
          <a href="/clinics" className={route.nav === "clinics" ? "active" : undefined}>
            Clinics
          </a>
          <a href="/about" className={route.nav === "about" ? "active" : undefined}>
            About
          </a>
        </nav>
      </header>
      {!API_CONFIGURED && (
        <p className="status err" role="alert">
          The site is not connected to its backend yet. Scans and clinic search will not work
          until it is.
        </p>
      )}
      <main id="view" ref={mainRef} className={`${route.className} view-enter`.trim()} key={path}>
        <View navigate={navigate} />
      </main>
      <footer>
        <span>Educational tool, not a medical device. Always consult a dermatologist.</span>
        <span className="fl">
          <a href="/about">Privacy</a>
          <a href="https://github.com/ashhal-kaleem/ai-derm-assistant">GitHub</a>
        </span>
      </footer>
      <InstallPrompt />
    </div>
  );
}
