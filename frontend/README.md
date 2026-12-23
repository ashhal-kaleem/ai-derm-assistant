# DermAssist — frontend

React + Vite, one page per route, no account and no history. The API is a
separate project; this directory only knows its base URL at build time.

## Layout

```
index.html            the only HTML file: head and the React root
vite.config.js        build config; injects the API base URL, fails without it
build.js              thin wrapper so Vercel's `node build.js` build command works
vercel.json           SPA rewrite for every route + security headers
public/               favicon and the home photograph, copied as-is
src/main.jsx          entry point
src/App.jsx           shell (header/footer) and the five-route router
src/config.js         API base URL from the build environment
src/api.js            backend client; every error message is patient-readable
src/ui.js             tier, class and status text
src/state.js          the last scan, held in memory for the tab
src/motion.js         reveal stagger, analyse progress bar
src/css/              tokens, base, pages and motion styles (unchanged design)
src/effects/          the canvas heading effect used on the home page
src/views/*.jsx       one component per route
```

## Routes

| Route | View | Notes |
|---|---|---|
| `/` | `views/Home.jsx` | |
| `/scan` | `views/Scan.jsx` | uploads to `POST /predict` |
| `/result` | `views/Result.jsx` | needs a scan in memory, else redirects to `/scan` |
| `/clinics` | `views/Clinics.jsx` | `GET /clinics` after the browser shares a location, or a typed place via `GET /geocode` |
| `/about` | `views/About.jsx` | |

## Develop and build

```bash
npm install
npm run dev        # Vite dev server; API defaults to http://localhost:8000
npm run lint       # oxlint
VITE_API_BASE_URL=https://your-api.example npm run build
```

`dist/` is then a plain static site. A production build without
`VITE_API_BASE_URL` (or the older `DERMASSIST_API_BASE_URL`, still honoured for
the existing Vercel project) fails on purpose: deploying a site that cannot
reach its backend should be a red build, not a broken scan page. In Vercel,
set the variable on the frontend project for Production (and Preview if
previews should call the real API), then redeploy.

## Design rules

- No account, no history. The result lives in memory for the tab and nothing is
  written to storage.
- Nothing on the page tells a patient a lesion is harmless; the wording matches
  the backend's own validator.
- Every animation is decoration: `prefers-reduced-motion` turns all of it off.
