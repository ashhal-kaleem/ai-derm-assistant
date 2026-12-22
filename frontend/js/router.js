// A very small client-side router.
//
// One HTML shell, one view module per route, loaded on demand. Each view gets
// the <main> element to render into and may return a cleanup function that
// runs before the next view replaces it.

import { reveal } from "./motion.js";

const ROUTES = {
  "/": { title: "DermAssist — a second look at your skin", load: () => import("./views/home.js"), nav: "" },
  "/scan": { title: "Scan — DermAssist", load: () => import("./views/scan.js"), nav: "scan" },
  "/result": { title: "Result — DermAssist", load: () => import("./views/result.js"), nav: "scan" },
  "/clinics": { title: "Clinics — DermAssist", load: () => import("./views/clinics.js"), nav: "clinics" },
  "/about": { title: "About — DermAssist", load: () => import("./views/about.js"), nav: "about" },
};

let cleanup = null;
let currentPath = null;

function normalise(path) {
  if (!path) return "/";
  const trimmed = path.replace(/\/+$/, "");
  return trimmed === "" ? "/" : trimmed;
}

function setActiveNav(name) {
  document.querySelectorAll("header nav a").forEach((link) => {
    link.classList.toggle("active", link.dataset.nav === name);
  });
}

async function render(path) {
  const route = ROUTES[path] || ROUTES["/"];
  const view = document.getElementById("view");

  if (typeof cleanup === "function") {
    try {
      cleanup();
    } catch (err) {
      // A failing teardown must never block the next view.
    }
  }
  cleanup = null;

  currentPath = path;
  document.title = route.title;
  setActiveNav(route.nav);

  const module = await route.load();
  view.className = module.className || "";
  view.innerHTML = "";
  cleanup = (await module.render(view)) || null;

  // Every view's [data-reveal] nodes are staggered here, so no view has to
  // remember to do it. Content added later staggers itself.
  reveal(view);

  // Re-adding the class after a reflow restarts the animation, which a plain
  // innerHTML swap would not do.
  view.classList.remove("view-enter");
  void view.offsetWidth;
  view.classList.add("view-enter");

  window.scrollTo(0, 0);
  document.dispatchEvent(new CustomEvent("view:rendered", { detail: { path } }));
}

export function navigate(path, options = {}) {
  const next = normalise(path);
  if (next === currentPath && !options.force) return;
  if (options.replace) window.history.replaceState({ path: next }, "", next);
  else window.history.pushState({ path: next }, "", next);
  render(next);
}

function linkTarget(event) {
  if (event.defaultPrevented || event.button !== 0) return null;
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return null;
  const anchor = event.target.closest && event.target.closest("a[href]");
  if (!anchor) return null;
  if (anchor.target && anchor.target !== "_self") return null;
  if (anchor.hasAttribute("download")) return null;
  const href = anchor.getAttribute("href");
  if (!href || href.startsWith("#") || href.startsWith("http") || href.startsWith("mailto:")) {
    return null;
  }
  return anchor;
}

export function start() {
  document.addEventListener("click", (event) => {
    const anchor = linkTarget(event);
    if (!anchor) return;
    event.preventDefault();
    navigate(anchor.getAttribute("href"));
  });

  window.addEventListener("popstate", () => render(normalise(window.location.pathname)));

  render(normalise(window.location.pathname));
}
