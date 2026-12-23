# DermAssist — frontend

One HTML shell, client-side routing, no framework and no build step beyond a copy.
The API is a separate project; this directory only knows its base URL at build time.

## Layout

```
index.html        the only HTML file: head, header, <main id="view">, footer
css/tokens.css    colours, type scale, spacing, radii
css/base.css      reset, typography, buttons, form fields, header and footer
css/pages.css     per-screen layout: home, scan, result, clinics, about
css/motion.css    reveal, progress and reduced-motion rules
js/main.js        entry point, boots the router
js/router.js      route table, history handling, view lifecycle
js/state.js       the last scan, held in memory for the tab
js/api.js         backend client; every error message is patient-readable
js/ui.js          tier, class and status text, shared controls
js/motion.js      stagger, progress bar
js/views/*.js     one module per route, loaded on demand
assets/home-arm.jpg   the home photograph
build.js          copies to dist/ and substitutes the API base URL
vercel.json       rewrites so /scan, /result, /clinics and /about survive a reload
```

## Routes

| Route | View | Notes |
|---|---|---|
| `/` | `views/home.js` | |
| `/scan` | `views/scan.js` | uploads to `POST /predict` |
| `/result` | `views/result.js` | needs a scan in memory, else redirects to `/scan` |
| `/clinics` | `views/clinics.js` | `GET /clinics` after the browser shares a location |
| `/about` | `views/about.js` | |

Each view module exports `className` (applied to `<main>`) and `render(root)`,
which may return a cleanup function that runs before the next view replaces it.

## Build

```bash
DERMASSIST_API_BASE_URL=https://your-api.example node build.js
```

`dist/` is then a plain static site. Without the environment variable the build
falls back to `http://localhost:8000` outside production and warns in production.

## Design rules

- No account, no history. The result lives in memory for the tab and nothing is
  written to storage.
- Nothing on the page tells a patient a lesion is harmless; the wording matches
  the backend's own validator.
- The site works without JavaScript as far as the markup allows, and every
  animation is decoration: `prefers-reduced-motion` turns all of it off.
