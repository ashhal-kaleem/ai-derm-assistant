# Changelog — DermAssist AI

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Installable PWA: web app manifest
  (`DermAssist` short name, standalone display), Apple touch icon and
  iOS standalone meta tags, and the "Scan the Spot" icon (lesion blob in
  camera focus brackets) generated as 192/512/maskable/180 PNGs at build
  time by `frontend/scripts/generate-icons.mjs` (the repo push path is
  text-only, so the artwork is pixel maths in a script, output
  gitignored). The website is unchanged in the browser; installed, it
  opens full-screen from the home screen and still needs internet for
  scan/clinics/summary. An in-page install pill (bottom of every page)
  opens Chrome's real install dialog via beforeinstallprompt, or shows
  manual steps on iOS / before the event fires; hidden when standalone
  and for 14 days after dismissal. Opening the installed app (standalone display mode only;
  never on the plain web) shows an inline boot splash (icon with a moving scan line, name, tagline, progress
  bar) painted before the JS bundle arrives and faded out by main.jsx
  after first paint; after 12 s it admits it is waiting on the
  connection instead of spinning forever. A conservative service
  worker (`public/sw.js`) makes Chrome/Android install the app
  full-screen instead of adding a browser-tab shortcut (observed on
  the owner's phone 2026-12-25): network-first navigations with the
  cached shell only as an offline fallback, content-hashed assets
  cache-first, icons/manifest stale-while-revalidate, and the API
  origin (scans, photos, results) never intercepted or cached.

### Removed
- `render.yaml` and the Render deploy instructions in
  `docs/worker-deployment.md`. There is no Render deployment: the
  Blueprint tried on 2026-12-25 was deleted the same day after service
  creation failed three times (December free instance-hours exhausted,
  751.45/750), and the original Render backend was retired in November
  2026. The Railway worker packaging (`Dockerfile.worker`, `worker.py`,
  `railway.json`) remains in the repo; production inference moved to a
  Hugging Face Space worker on 2026-12-26 (see Changed). The Railway
  `dermassist-worker` service itself was also deleted on 2026-12-25 at
  the owner's request (project left empty; worker URL verified 404,
  production health unaffected).

### Changed
- Production serves the full three-member ensemble through the Hugging Face
  Space inference worker (`model_mode: "worker"`, `degraded: false`) instead
  of the compact EVA02-only configuration. Measured on 2026-12-26: a scan
  with the heatmap inline and the Supabase save takes 6.2-6.7 s, against
  10.85 s on the compact in-process configuration; `/infer` on the worker is
  3.3-3.9 s. Temperature, the 0.34 melanoma threshold and the risk bands are
  unchanged and still applied in the backend. `MODEL_CARD.md`, `README.md`
  and `docs/worker-deployment.md` now state which configuration is live and
  label compact as the previous config and fallback.
- Docs brought back in line with the worker serving change: README
  deployment status, limitations, architecture and summary timing,
  MODEL_CARD variant dates and production truth, worker-deployment
  host notes (free Gradio/ZeroGPU Space, keep-warm ping) and CONTEXT.md
  current state no longer describe compact EVA02-only as production.
- `training/v3/README.md` corrected to the stored metrics: balanced accuracy
  75.36% and macro F1 76.24% (was 74.9% and 0.758), copied from
  `backend/checkpoints/v3/model_v3.json`, which now matches `MODEL_CARD.md`.
- Clinic finder now answers from Google Places (New) Text Search: one
  backend call with a 25 km circle, Pro field mask only (`id`,
  `displayName`, `formattedAddress`, `location`, `types`,
  `googleMapsUri`), ranked dermatology-first and split at 10 km on the
  page. Measured 2026-12-25: 0.31 s Nashik, 0.28 s Lahore, against
  13-18 s for the Overpass tier. Removed with it: the browser-side
  Photon + Overpass search (`clinicSearch.js`), the Overpass service and
  its circuit breaker, the bundled Pakistan snapshot and its builder,
  the 10-minute browser cache and the 6-hour edge cache (Google's terms
  do not allow caching place names or addresses), and the embedded
  OpenStreetMap tile map with its numbered pins (Places data may only be
  shown on a Google map). No phone number and no rating: both are
  Enterprise-tier fields. New `places_usage` monthly counter
  (`PLACES_MONTHLY_CAP`, default 32,000) stops the call before the
  monthly allowance is spent.
- Heatmap is inline with the result again (owner decision 2026-12-25,
  same day as the entry below): the frontend requests
  `generate_summary=false` only, so result + occlusion heatmap arrive in
  one response; `POST /heatmap` remains as a fallback path and the
  summary stays lazy for the PDF. Warm compact smoke with inline
  heatmap: 13.3 s. Scan page also warms the backend on mount, uploads
  shrink to 1024 px, ONNX threads default to 1.
- Camera is a fixed full-viewport portion on laptop and mobile
  (`100dvh`, body scroll locked, frame sized from width and remaining
  height: 4:3 landscape, 3:4 portrait phones); capture crops to the
  framed portion instead of the native sensor area.
- Clinic search runs Photon and Overpass in parallel in the browser,
  renders the first tier progressively, and caches 10 minutes per
  ~1 km area (measured Photon 5.5 s / Overpass 6.3 s near Manawan;
  the old sequential flow stacked to 12-25 s+). Ranking, 10 km
  nearest-first list, 25 km dermatologist section, dental guard, and
  name+address directions are unchanged.
- Animation pass in the existing motion layer: probability bars grow
  to their true values staggered, heatmap delay removed, camera modal
  settles in, clinic pins pop in, status/button/drop micro-motion;
  all covered by `prefers-reduced-motion`.
- README rewritten to current truth: live links, serving-variant
  metrics table (full / selective INT8 / all-INT8 / compact
  production), deployment status dated 2026-12-25, browser-first
  clinic tiers, corrected test count (130) and CI description.

### Changed (superseded same day)
- Scan result returns before the decoration: `/predict` accepts
  `include_heatmap=false` and the frontend now requests
  `generate_summary=false&include_heatmap=false`, so neither the
  occlusion heatmap (~69% of compact prediction time measured on 1 CPU:
  6.9 s of 10.0 s) nor the Groq summary blocks the result page. New
  `POST /heatmap` serves the overlay afterwards (same validation and
  one-at-a-time slot; explainability only, prediction maths unchanged),
  and the clinical summary is generated lazily via `/clinical-summary`
  when the PDF report is downloaded. Compact production smoke before
  this change: 13.5-14.1 s per prediction.

### Added
- Standalone inference worker packaging (`backend/Dockerfile.worker`,
  `backend/requirements-worker.txt`, Render Blueprint `render.yaml`,
  `docs/worker-deployment.md`): the full validated ensemble runs on a
  container host and the Vercel backend delegates via
  `INFERENCE_WORKER_URL`, because Vercel serverless CPU measured ~88 s per
  prediction. Model files are downloaded from GitHub LFS media and
  SHA-256-verified at image build. Worker `/health` reports exact members
  and degraded state; `/infer` fails closed in production without a token.
  Frontend scan timeout raised 45 s -> 120 s to cover free-host wake-up.
- Selective-INT8 worker variant (`dermassist-v3-ensemble-selint8`,
  `model_mode: "full_ensemble_selective_int8"`): the fp32 ensemble
  OOM-killed on Railway Free (512 MB; peak 521 MB measured 2026-12-25)
  after ~88 s/prediction on Vercel, so the worker image now quantizes
  ConvNeXt-V2-T to dynamic INT8 at build time (build fails unless the
  output SHA-256 equals the evaluated artifact), keeps EfficientNetV2-S
  fp32 and EVA02-S INT8 (weights 222.5 MB -> 139.4 MB). Full-split
  evaluation (n=1,975): accuracy 0.8294, macro F1 0.7127, melanoma
  recall 0.8691, malignant AUC 0.9489 — macro F1 misses the pre-set
  <=0.01-drop gate versus the fp32 configuration, so the variant reports
  its own mode/version and metrics (MODEL_CARD.md) and never the
  full-ensemble numbers. Compact EVA02-only remains the fallback.

### Fixed
- Production `/predict` timed out on Vercel (no response within 90-120 s,
  measured 2026-12-25) even though `/health` reported the full ensemble
  loaded: every TTA view and occlusion patch was its own sequential ONNX
  run, 22 per prediction. Execution is now batched — 4 TTA views in one
  run per member, occlusion patches chunked by 5 on the INT8 member
  (explainability only). Same members, views, preprocessing, temperature
  and threshold, so the validated metrics configuration is unchanged.
  Run count per prediction: 22 -> 5.

### Added
- Open-source licensing, split by artifact: source code under Apache-2.0
  (`LICENSE`), trained weights under CC BY-NC 4.0 with HAM10000 attribution
  (`NOTICE`), and `MODEL_CARD.md` with intended use, measured metrics,
  limitations, and the validation/regulatory gates before any real-user
  triage claim. Product direction set by the owner: free, non-commercial
  product for real users.
- `/health` now reports the exact serving model configuration:
  `model_version`, `model_mode` (`full_ensemble`/`compact`/`worker`/
  `unavailable`), `active_members`, `expected_members`, and `degraded`.
  A compact or unavailable model reports `status: "degraded"` instead of
  looking healthy; full-ensemble metrics apply only to a deployment whose
  health says `model_mode: "full_ensemble"`.
- Root `README.md` with measured full-ensemble metrics, the compact
  single-model production warning, local setup, and deployment status.

### Changed
- Removed Geoapify completely. `/clinics` answers from the OpenStreetMap Overpass
  tier with the bundled India snapshot behind it, and `/geocode` resolves typed
  places through Nominatim with Photon as the fallback. The provider module, the
  `geoapify` source value, the `unconfirmed` empty-answer state, the
  `GEOAPIFY_API_KEY` / `GEOAPIFY_TIMEOUT_SECONDS` settings and the env example
  entries are deleted.

### Fixed
- Clinic search: dropped the two dead Overpass mirrors (kumi.systems answers 200
  with an HTML error page, nchc.org.tw no longer resolves), raised the
  per-attempt mirror timeout to the 10.6 s the surviving mirror needs, logged the
  previously silent skip when `GEOAPIFY_API_KEY` is unset, and put the whole
  `/clinics` request on one 30 s budget (Geoapify 16 s, live tier 14 s) so a slow
  worldwide tier cannot spend the function limit or turn a usable answer into a
  503.
- Stale documentation: `CONTEXT.md` and `docs/architecture.md` now describe
  the Vercel deployment (not Render/Streamlit); `frontend/.env.example` points
  at the Vercel API instead of the retired Render URL;
  `backend/.env.example` documents the worker, JWT, bucket, and admin
  variables the code actually reads.

## [3.0.0] - 2026-12-08 (main)

### Changed
- Backend serves only the v3 ensemble (ConvNeXt-V2-T + EfficientNetV2-S fp32,
  EVA02-S INT8, 4-view TTA, temperature 0.5973, melanoma threshold 0.34);
  API version 3.0.0. Hosting moved from Render to Vercel serverless; the
  Vercel bundle excludes the two fp32 members, so that deployment runs the
  compact EVA02-only mode unless `INFERENCE_WORKER_URL` is set.
- `/clinical-summary` replaces `/api/v1/clinical-summary`; all other `/api/v1/*` aliases removed.
- Prediction response drops v1 fields (`top_class`, `top_name`, `raw_confidence`, `calibrated_confidence`, `temperature`, `uncertainty_score`, `saliency_heatmap_base64`, `clinical_summary`); `probabilities` kept.
- Groq calls: 8 s timeout, no retries, safer patient prompt, model
  `openai/gpt-oss-120b` with `openai/gpt-oss-20b` fallback.
- Runtime dependencies pinned in `backend/pyproject.toml` (Vercel installs
  from it); dev requirements split out. Docker/Render files removed.

### Added
- Supabase Auth (JWT/RLS) and cross-device lesion history
  (`GET /history/lesions`).
- One-at-a-time prediction slot (503 when busy) and per-IP rate limit (429)
  with rate-limit feedback in the UI.
- Request id header and access log. Clinic search cache. Backend + frontend
  CI workflow.

### Removed
- Training-only code and deps (dataset split, temperature fitting, ECE, scipy, pandas, huggingface-hub), unused password hashing, `backend/render.yaml`, `load_dotenv(override=True)`.

### Security
- Admin routes fail closed without `ADMIN_API_KEY`. Upload read capped before full load. Inference errors no longer expose internals.

## [2.0.2] - 2026-10-16

### Fixed
- `routes.py`: `save_scan()` call replaced with correct `record_scan()` — method name, parameter names, and parameter type were all mismatched; every cloud save was silently failing via bare `except: pass`. Added proper `logger.warning()` on failure.
- `routes.py`: Removed unused `ScanRecord` import; added `logging` import.
- `history_service.py`: `lesion_id` generation replaced `hash()` (non-deterministic across restarts in Python 3.3+) with `hashlib.sha256` — same lesion name now always maps to the same ID.
- `onnx_engine.py`: Fixed HuggingFace fallback — `resolved_path` was always truthy so the `if not resolved_path` guard never triggered. Rewritten as explicit 4-step resolution chain (caller path → alt path → default relative path → HF download).
- `models.py`: `vasc` (Vascular Lesions) moved from `yellow/Monitor` to `green/Benign` in `map_risk_tier()` — consistent with its `RiskLevel.BENIGN` catalog entry.
- `main.py`: FastAPI version bumped from `"1.0.0"` to `"2.0.1"` to match `api_root()` manifest.
- `schemas.py`: `ClinicalSummaryResponse.model` changed from hardcoded `"llama-3.3-70b-versatile"` to `Optional[str] = None`; actual model used is now returned from route.

## [2.0.1] - 2026-10-16

### Fixed
- `groq_service.py`: Replaced invalid model IDs (`qwen/qwen3.8-27b`, `openai/gpt-oss-120b`) with valid Groq model IDs (`llama-3.1-8b-instant`, `gemma2-9b-it`) in fallback chain.
- `groq_service.py`: Primary model now uses `self.model` (injected from `GROQ_MODEL` config) instead of hardcoded string; `DEFAULT_KEY` sentinel replaced with `Optional[str] = None`.
- `config.py`: `INPUT_SIZE` corrected from `224` to `380` to match EfficientNet-B4 native resolution used in `onnx_engine.py`.
- `inference_service.py`: Default temperature corrected from `1.25` to `1.0` to match `DEFAULT_TEMPERATURE` in config.
- `dependencies.py`: `get_groq_service()` now injects `GROQ_MODEL` setting into `GroqService`.
- `routes.py`: `/api/v1/clinical-summary` endpoint converted to use `Depends(get_groq_service)` for consistent dependency injection; removed duplicate inline `get_groq_service()` call.

## Early development (pre-2.0.1; undated in the original changelog)

### Added
- Phase 0: Complete 6-Sphere Research Dossier covering HAM10000 benchmarks, patient-aware splitting, temperature scaling, and ONNX deployment.
- Phase 1 & 2: Architectural blueprint with decoupled layers, Pragmatic Balance topology, and 100% Stateless Cloud-First Supabase persistence (Database & Storage).
- Phase 3: Formal documentation SSOT scaffolding (`docs/PRD.md`, `docs/architecture.md`, `AGENTS.md`, `CONTEXT.md`).
- Phase 4: Production EfficientNet-B4 ONNX serving with Grad-CAM saliency heatmaps.
- Replaced Google Gemini with Groq LPU (llama-3.3-70b-versatile) for sub-250ms patient clinical advisory generation.
- Added comprehensive unit tests and automated fallback to static medical cards.
