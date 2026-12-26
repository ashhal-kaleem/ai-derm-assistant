# CONTEXT.md — DermAssist AI

> **Living Workspace Memory & Execution Engine**  
> 1. Read this file FIRST at the start of every session to rehydrate state.  
> 2. Respect Active Task Scope: Modify ONLY targeted files for the current step.  
> 3. Never mark `[x]` without live verification (exit code 0).  
> 4. Keep this file lean (< 350 lines). Update as the FINAL step of every session.  

---

## 🧭 1. Project Snapshot & Runtime State
- **Core Purpose:** Calibrated, explainable skin lesion triage assistant (educational, not a medical device) with lesion-disjoint training splits and ONNX inference.
- **Current Honest State (2026-12-26):** v3 ensemble on `main`; backend + frontend CI. Full-ensemble test metrics (n=1,975): accuracy 0.8359, macro F1 0.7624, melanoma recall 0.8534, malignant AUC 0.950. Production (Vercel frontend + backend) delegates inference to a Hugging Face Space worker serving the full three-member ensemble (`model_mode: "worker"`, `degraded: false`, scan 6.2-6.7 s warm measured 2026-12-26); compact EVA02-INT8-only (acc 0.7706, macro F1 0.6594) is the documented fallback. Installable PWA with service worker; clinic finder is Google Places (New). Viva 2026-12-28. Dated sections below are history.
- **Active Working Branch:** `main`
- **Local Dev Environment:**
  | Service | Host / Port | Status | Verification Command |
  |---|---|---|---|
  | FastAPI REST API | `localhost:8000` | Ready | `curl -s http://localhost:8000/health` |
  | React frontend | `localhost:5173` | Ready | `cd frontend && npm run dev` |
  | Cloud DB/Auth/Storage | Supabase (PostgreSQL, `scans` bucket) | Remote Cloud | `GET /health` configured flags |
- **Live production:** the backend and frontend run on Vercel. Hostnames are kept out of this repository; take them from the Vercel project. `GET /health` on the backend is the source of truth for whether the ONNX ensemble loaded and whether Groq and Supabase are configured.
- **Primary Specifications:**
  - Product Specs & PRD: [`docs/PRD.md`](docs/PRD.md)
  - Architecture & Blueprint: [`docs/architecture.md`](docs/architecture.md)
  - Developer Handbooks: [`AGENTS.md`](AGENTS.md)
  - Ratchet Invariants: [`decisions.log`](decisions.log)

---

## 🗣️ 2. Canonical Domain Vocabulary & Invariants
Canonical project nouns to eliminate semantic drift, schema naming bugs, and LLM synonyms:
- **Lesion**: Unique physical cutaneous anomaly identified by `lesion_id`.
- **Image**: Specific photographic record identified by `image_id` (a single lesion can have multiple images).
- **Diagnosis**: 7 canonical classes (`akiec`, `bcc`, `bkl`, `df`, `mel`, `nv`, `vasc`).
- **Temperature ($T^*$)**: Scalar parameter for probability calibration.
- **Occlusion map**: saliency heatmap from masking 3x3 image patches on the EfficientNetV2-S member.
- **v3 ensemble**: production model (ConvNeXt-V2-T, EfficientNetV2-S, EVA02-S) with metadata, T=0.5973, melanoma threshold 0.34.

---

## ⚡ 3. Session Handover & State Rehydration (Pick Up Here)
- **Session Timestamp:** 2026-12-26 (docs/README updated for HF worker serving; the dated sections below are history, not current state)
- **Current Honest State:** production serves the full ensemble via the HF Space worker since 2026-12-26 (see Snapshot); LICENSE/NOTICE/MODEL_CARD landed 2026-12-25 (Apache-2.0 code, CC BY-NC 4.0 weights); PWA install + service worker live; Google Places clinic finder live. Open: save_to_cloud consent/retention, distributed rate limiting, phone-photo/skin-tone validation, regulatory pathway, typed "UET Lahore" geocode gap, stale PR #18. Viva 2026-12-28: demo reliability and actual numbers first, no risky production change without a tested fallback.
- **Active Working Branch:** `main`
- **Verified at 2026-12-26 check:** live backend `/health` healthy, `model_mode: "worker"`, `degraded: false`, Groq + Supabase configured; live frontend carries the PWA manifest/service worker and latest animation bundle. Local model files are LFS pointers, so local model-loading tests fail while CI (real LFS weights) passes - do not claim a local pass until run.
- **Recently Touched Files:** `README.md`, `MODEL_CARD.md`, `CONTEXT.md`, `CHANGELOG.md`, `docs/worker-deployment.md`.
- **Active Blockers & Pending Decisions (Awaiting Human):** save_to_cloud consent/retention; distributed rate limiting; external validation + regulatory pathway; typed-UET geocode choice; closing stale PR #18.
- **Active Gotchas:** model weights are Git LFS objects (pointer files locally until `git lfs pull`); the Vercel bundle excludes the two fp32 members, so without the worker URL production falls back to compact EVA02-only; never present one serving variant with another's metrics - `/health` `model_mode`/`degraded` is the truth. Vercel free deployment rate limit was hit 2026-12-25: batch deploys, do not waste them.
- **Immediate Next Step:** viva prep from actual numbers (2026-12-28); keep production stable, verify `/health` before quoting any serving claim.

---

## 🔁 4. The Per-Change Atomic Loop

Every task follows a strict 4-step atomic verification cycle:
1. **Scope**: Identify and touch ONLY the target files listed in Section 3.
2. **Write**: Implement the smallest isolated increment of functionality.
3. **Verify Locally**: Run targeted terminal command (`pytest ...`, `curl ...`).
4. **Sync State**: Mark item `[x]` ONLY after exit code `0`, and update Handover & Touched Files above.

---

## 📋 5. Phased Build Roadmap & Verification Checklist

### Phase 1 — Foundations & External Dependency Verification
- [x] **1.1 Requirements & Python Environment** → verify: `pip check`
- [x] **1.2 Supabase Cloud Connection & Storage** → verify: `python3 -c "import supabase; print(supabase.__name__)"`
- [x] **1.3 Static Knowledge Cards JSON** → verify: `python3 -m json.tool app/knowledge_cards.json > /dev/null`

---

### Phase 2 — Core Algorithmic & ML Engine
- [x] **2.1 Dataset Loader & StratifiedGroupKFold** → verify: `pytest tests/test_dataset_leakage.py -v`
- [x] **2.2 Temperature Scaling & ECE Module** → verify: `pytest tests/test_calibration.py -v`
- [x] **2.3 ONNX Inference Engine Wrapper** → verify: `pytest tests/test_onnx_engine.py -v`
- [x] **2.4 Grad-CAM Heatmap Extraction** → verify: `pytest tests/test_explainability.py -v`

---

### Phase 3 — Service Layer & External Adapters
- [x] **3.1 InferenceService Facade** → verify: `pytest tests/test_inference_service.py -v`
- [x] **3.2 Groq Clinical Advisor Adapter** → verify: `pytest tests/test_services.py -v`
- [x] **3.3 History & Scan Repository** → verify: `pytest tests/test_history_service.py -v`
- [x] **3.4 FastAPI Production REST API Layer** → verify: `pytest tests/test_api.py -v`
- [x] **3.5 PRD v2.0 Backend Upgrades (/report, /history/{id}, /clinics, canonical /predict)** → verify: `pytest tests/test_v2_features.py -v`

---

### Phase 4 — Presentation & Web Application (Vercel Frontend + Backend; Render retired 2026-11-22)
- [x] **4.1 Production Multi-Screen Vite React UI** → verified: `cd frontend && npm run build` (Exit Code 0)
- [x] **4.2 Screen 1: Scan & Upload Engine** → verified: Aceternity FileUpload, ImageScanLoader laser, BlurText, SoftAurora, Stepper
- [x] **4.3 Screen 2: Diagnosis, Compare & PDF Export** → verified: Aceternity Compare Grad-CAM slider, 3-tier Risk Badge, Probability distribution, PDF generation
- [x] **4.4 Screen 3: Longitudinal Lesion History** → verified: Aceternity Timeline, risk escalation flags, scan timeline
- [x] **4.5 Screen 4: Geolocation Clinic Finder** → verified: 3D Pin, GPS acquisition, one fixed 50 km radius (no radius control), Google Maps navigation
- [x] **4.6 Permanent Medical Disclaimer & Governance Footer** → verified: Regulatory notice, data sovereignty commitment
---

### Phase 5 — Quality Review, Testing & Release
- [x] **5.5 Cloud Deployment Blueprint** → originally Render/Docker; superseded 2026-11-22 by Vercel serverless (Render/Docker files removed)
- [x] **5.1 Zero Patient Leakage Verification Gate** → verify: `pytest tests/test_dataset_leakage.py`
- [x] **5.2 Calibration ECE Target Gate (< 5%)** → verify: `pytest tests/test_calibration.py`
- [x] **5.3 Real Live Backend Verification Gate** → verified: `scratch/test_live_backend.py` with real lesion image (Exit Code 0)
- [x] **5.4 Production API Root Manifest Gate** → verified: GET / manifest - [x] **5.4 Production Hardening Gate (SQLite WAL, EXIF, Groq Fallback)** → verified: `data/dermassist.db` - [x] **5.3 Real Live Backend Verification Gate** → verified: `scratch/test_live_backend.py` with real lesion image (Exit Code 0) live Groq LPU (Exit Code 0) 19 passing tests (Exit Code 0)
- [x] **5.6 Live Production Deployment** → originally Render; now Vercel (see Section 1). Check `/health` on the deployment for current configured flags.


## 2026-11-14 Safety and Robustness Batch
- Implemented conservative image-quality gating (minimum dimensions, Laplacian sharpness, contrast) with structured 422 responses for unusable uploads.
- Added three-zone routing (`green`, `yellow`, `red`), bounded original/horizontal/vertical flip TTA, and measured `inference_ms` metadata. Malignant and abstained outputs are never treated as green/actionable.
- Added malignant-result acknowledgment UI, model/head/image audit metadata, additive Supabase migration fields, and longitudinal class/risk/confidence change detection with dermatologist-review messaging.
- Added feedback submission and in-process aggregation endpoints with class-pair counts plus frontend controls.
- Verification: `python3 -m compileall -q backend/src` passed; `PYTHONPATH=backend pytest backend/tests -q` passed 21 tests; `cd frontend && npm run build` passed; `npm run lint` passed with 0 errors and 10 pre-existing warnings; `git diff --check` passed.
- Known limitation: feedback aggregation is process-local until a durable feedback table/RLS policy is deployed; the existing seven-class taxonomy is unchanged; no new validated temperature value was claimed.

## 2026-11-16 Candidate Artifact Safety
- Downloaded Kaggle Version 12 candidate artifacts to `/home/ubuntu/Downloads/kaggle_v12/`; production `backend/checkpoints/` was not modified.
- Candidate validation: lesion-disjoint final-test accuracy 0.8580, balanced accuracy 0.7000, macro F1 0.7116; BCC recall 0.7500; MEL recall 0.6190. Independent calibration reduced ECE 0.0832 → 0.0351 with temperature 1.5698.
- ONNX Runtime smoke test passed with input `1x3x380x380`, `features` `1x1792x12x12`, and seven-class head shape `[7,1792]`.
- Fixed the safe Kaggle notebook builder packaging cell to require and include `.onnx.data` plus matching `head_v2.json`, with ZIP completeness assertions. Existing Version 12 ZIP was intentionally not treated as deployable because it omitted `.onnx.data`.
- Verification: `PYTHONPATH=backend pytest backend/tests -q` passed 21 tests; `cd frontend && npm run build` passed; notebook builder syntax and packaging checks passed.

## 2026-11-16 Conservative Inference Guardrails
- Added provisional abstention gates in `backend/src/services/inference_service.py`: calibrated top probability must be at least 0.80, top-two margin at least 0.20, and normalized entropy at most 0.50 for an actionable result.
- Green routing is stricter and limited to benign classes (`bkl`, `df`, `nv`, `vasc`): confidence >= 0.85, margin >= 0.25, and normalized entropy <= 0.40. `akiec` routes yellow; `bcc` and `mel` route red for clinician review.
- Added deterministic threshold regression tests. Verification: compileall passed, targeted inference tests 4/4 passed, full backend suite 24/24 passed, and `git diff --check` passed.
- These are explicitly provisional engineering guardrails, not clinically validated operating points; production model weights remain unchanged.

## 2026-11-16 Comprehensive Security Hardening & Lockdown
- Secret & Key Protection: Hardened root and frontend `.gitignore` for `.env*`, `*.key`, `*.pem`, `*.db`, and credentials. Masked secret attributes (`GROQ_API_KEY`, `SUPABASE_KEY`, `ADMIN_API_KEY`) from Pydantic `Settings` repr and adapter `__repr__` to prevent accidental logging.
- Transport & HTTPS Everywhere: Added `security_headers_and_https_middleware` enforcing HSTS (2 years, subdomains, preload), X-Content-Type-Options `nosniff`, X-Frame-Options `DENY`, Referrer-Policy, CSP, and automated 301 HTTPS redirection for `x-forwarded-proto: http`. Configured edge security headers in `frontend/vercel.json`.
- CORS Hardening: Disallowed `allow_credentials=True` when wildcard `*` origins are used to comply with W3C/Fetch standards and prevent CSRF/credential leakage.
- Admin Surface & Docs Lockdown: Confirmed zero rogue admin pages; locked `/docs`, `/redoc`, and `/openapi.json` in production unless explicitly enabled via `ENABLE_DOCS`. Gated administrative endpoints (`/feedback/summary`) behind `X-Admin-Key` with constant-time verification.
- Password Hashing Utility: removed on 2026-11-21 (no route used it; the app has no user login by decision).
- Database Lockdown: Fixed `docs/supabase_schema.sql` by dropping dangerous public UPDATE and DELETE policies. Created `docs/security_lock_database.sql` for live RLS lockdown and restricted Storage buckets to validated image MIME types (15MB cap).
- Daily Backup System: Created `scripts/backup_supabase.py` with 30-day retention pruning and `.github/workflows/daily_backup.yml` running every midnight UTC (`0 0 * * *`).
- Upload Security: Added magic byte verification and 15MB file cap with Pillow decompression bomb protection (`MAX_IMAGE_PIXELS <= 25,000,000`). Sanitized API error outputs.
- Verification: `python scripts/security_audit.py` passed 35/35 checks (exit code 0); `pytest backend/tests/ -v` passed 31/31 tests (exit code 0); `cd frontend && npm run build` passed (exit code 0).

## 2026-11-16 Tier 1 Clinical & Quality Improvements
- Feature 1 (Skin Detection in Monitoring Mode): Implemented multi-phototype (Fitzpatrick I-VI) YCrCb + HSV skin chromophore detection in `quality_service.py`. Records `skin_detected` and `skin_fraction` in quality telemetry without altering image acceptance decisions (zero false rejections).
- Feature 2 (Patient Metadata Integration): Added optional clinical context fields (`age`, `sex`, `anatomical_site`, `history_of_melanoma`) in `/predict`, request schemas, and frontend `ScanScreen.jsx` collapsible accordion. Formatted into Groq prompt under segregated `Patient-Reported Context` with explicit rule forbidding model risk/prediction overrides. Missing metadata preserves baseline behavior with zero PII logging or persistence.
- Verification: Added `test_skin_detection.py` (5 tests) and `test_patient_metadata.py` (4 tests); full test suite passed 40/40 tests (exit code 0); frontend lint passed with 0 errors; production build succeeded in 1.13s (exit code 0).

## 2026-11-21 v3 Ensemble Rebuild (branch Dev)
- Replaced the EfficientNet-B4 model with the v3 three-model ensemble (ConvNeXt-V2-T@384, EfficientNetV2-S@384, EVA02-S@336), each using image + 19 metadata features. Weights in `backend/checkpoints/v3/` (Git LFS), config `model_v3.json`, training/export code in `training/v3/`.
- v3 test split (1,975 images, lesion-disjoint). With the 0.34 melanoma threshold (what the backend serves): accuracy 83.6%, balanced accuracy 74.9%, macro F1 0.758, melanoma recall 85.3%, malignant AUC 0.950. Without the threshold (plain argmax): accuracy 85.6%, balanced accuracy 75.8%, macro F1 0.772.
- Removed the legacy engine, `efficientnet_b4_ham10000.onnx`, `head_v2.json`, old training notebooks and core re-export shims.
- Verification: backend output matches training logits on 21 test images (21/21 same class, max logit diff 0.005).
- EVA02-S now runs as dynamic INT8 (`eva02_small_int8.onnx`, made by `training/v3/quantize_onnx.py`); ConvNeXt and EffNet stay fp32. Each TTA view runs as its own ONNX call. Full test re-run of the backend config (EVA02 INT8, 4 views): accuracy 83.6%, balanced accuracy 75.4%, macro F1 0.762, melanoma recall 85.3%, AUC 0.950 (no loss vs fp32).
- Measured on 2 CPU cores: peak RAM 439 MB (was 795 MB, Render limit 512 MB); ~6.4 s per prediction including the 4x4 occlusion heatmap (~3.1 s model, ~3.3 s heatmap). The 500 ms target is not met; latency work is still open.

## 2026-11-21 Backend production hardening (branch Dev)
- Decisions (Fardin): no user login/auth; every uploaded scan is saved to Supabase directly, no consent prompt.
- Load protection: one model run at a time (`MAX_CONCURRENT_PREDICTIONS=1`, queue wait 30 s then 503) so parallel requests cannot exceed 512 MB; per-IP rate limit 10/min on `/predict` and `/clinical-summary` (429). In-process only; needs a shared store for more than one instance.
- Admin routes fail closed (503) when `ADMIN_API_KEY` is unset. Upload read is capped at `MAX_UPLOAD_SIZE_MB` (413). Inference errors no longer leak exception text.
- Removed `load_dotenv(override=True)` from the Supabase client (it overrode real env vars). Settings read `.env` themselves.
- Groq: 8 s timeout, no SDK retries, failures logged; prompt no longer poses as a dermatologist and always tells the patient to confirm with one. Old models (`llama-3.3-70b-versatile`, `llama-3.1-8b-instant`, `gemma2-9b-it`) were shut down by Groq. Now `openai/gpt-oss-120b` with fallback `openai/gpt-oss-20b` (Fardin 2026-11-22: best model within free limits). Free plan per model: 30 RPM, 1K RPD, 8K TPM, 200K TPD (console.groq.com/docs/rate-limits). Calls use reasoning_effort=low, hidden reasoning, max 400 completion tokens.
- Clinic search: 10 s per Overpass mirror (was 25 s), 10-minute cache.
- Logging with request id (`X-Request-ID`) and an access log of method, path, status, ms (no bodies or query strings).
- Removed legacy: all `/api/v1/*` duplicate routes (frontend uses plain paths), v1 response fields except `probabilities`, `clinical-summary` moved to `/clinical-summary`; training-only code (`domain/dataset.py`, temperature fitting, ECE), unused password hashing, unused `LesionVisit`/`LesionEntity`, `APP_HOST`/`APP_PORT`, `backend/render.yaml` (the root `render.yaml` added later for the worker Blueprint was removed 2026-12-25; no Render deployment exists); deps `scipy`, `pandas`, `huggingface-hub`; internal `gemini_summary` field (DB column keeps its old name for now).
- Deploy: pinned `requirements.txt` (runtime) + `requirements-dev.txt` (pytest, httpx); Dockerfile uses `$PORT`, non-root user, HEALTHCHECK, fails the build on LFS pointer files; Render build also fails on LFS pointers; `.dockerignore` excludes `.env`. CI: `.github/workflows/backend-tests.yml` runs pytest with LFS checkout.
- Still open: Supabase tables/bucket are publicly readable (RLS allows public SELECT, bucket public); `GET /history` lists every user's scans; lesion ids come from the lesion name; Groq model choice; hosting plan; latency.

## 2026-11-22 Hosting moved to Vercel (branch production)
- Render account was suspended; backend moves to Vercel serverless (runs only on request, Hobby plan). Fardin chose this to keep the bill as low as possible.
- Added `backend/pyproject.toml` (`[tool.vercel] entrypoint = "src.api.main:app"`, build script `scripts/check_models.py` that fails on missing models or Git LFS pointers), `backend/vercel.json` (maxDuration 60 s, tests/scripts excluded from the function), `backend/.vercelignore`, `backend/.python-version` (3.12). Vercel project Root Directory = `backend`, Git LFS must be enabled in the Vercel project.
- Upload cap is now 4 MB (Vercel request body limit 4.5 MB on Hobby).
- Removed Render/Docker files: `render.yaml`, `backend/Dockerfile`, `backend/.dockerignore`, `.github/workflows/keepalive.yml` (pinging a serverless function only burns invocations).
- Vercel Hobby limits (docs, Nov 2026): 2 GB / 1 vCPU, 300 s max duration, Python bundle 500 MB (large functions beta up to 5 GB). Cold starts reload the ~213 MB of models. Latency on 1 vCPU not measured yet.
- Dependencies: Vercel installs from `backend/pyproject.toml` when it exists (an empty `[project]` left FastAPI uninstalled), so runtime pins moved there and `backend/requirements.txt` was removed. Tests: `uv pip install -r pyproject.toml -r requirements-dev.txt`.

## 2026-12-20 README and stale-docs fix
- Added root `README.md`: measured full-ensemble metrics from `model_v3.json`, explicit compact single-model production warning, local setup (Git LFS, backend, frontend), API table, limitations, and dated deployment status. No public demo link is claimed while the frontend deployment is protected.
- Updated stale notes to current facts instead of deleting them: Section 1/3 snapshot above, Phase 4/5 deployment lines, `CHANGELOG.md` (3.0.0 dated 2026-12-08 on main, Docker/Render claims removed), `frontend/.env.example` (Vercel API URL, was Render), `backend/.env.example` (worker/JWT/bucket/admin variables), and `docs/architecture.md` (React frontend, Vercel, current Groq model, no sub-250ms claim).
- Not done in this change: LICENSE choice (owner decision), closing stale PR #18, live deployment config, compact-mode metrics, test/build run.

## 2026-12-23 Clinic search: dead mirrors, silent skips, and a request budget
- Removed the two dead Overpass mirrors from `OVERPASS_URLS`: kumi.systems answers 200 with an HTML error page (its database is missing) and nchc.org.tw no longer resolves. Re-measured on 2026-12-23 from a clean connection: overpass-api.de answered 502 at capacity in 0.5 s, maps.mail.ru answered 200 in 10.6 s, kumi.systems 200 with the error page, nchc.org.tw no DNS record. The comment above the list now matches what is in it.
- Geoapify is gone from the whole app: the Places provider, its ladder, the `geoapify` source, the `unconfirmed` empty-answer state it existed to resolve, both settings, the env example lines and its tests are deleted, not left inert. `/clinics` now answers from the live Overpass tier with the India snapshot behind it, and `/geocode` uses Nominatim with Photon as the fallback (both keyless).
- The whole `/clinics` request keeps its 30 s budget, now spent entirely on the live tier.
- Docs corrected to match the code: the README clinic section (there is a bundled India snapshot; Overpass goes first inside India; one radius, no widening ladder) and the frontend's own clinic comment.
- Verification: `ENVIRONMENT=production .venv/bin/python -m pytest -q` 175 passed; `ruff check src/ tests/ --select F401,F841,G201,F811,F821` clean; `scripts/security_audit.py` 33 passed; `cd frontend && npm run build` passed.

## 2026-12-23 Pakistan snapshot and a per-country bundle set
- Added `backend/data/pakistan_health_facilities.json.gz`, built by `backend/scripts/build_clinic_dataset.py --country pak` from the HDX HOT OSM Pakistan health-facilities export (last modified 2026-12-03, ODbL). 5,234 features in, 77 dermatology rows and 33 general-fill rows out, 0.01 MB gzipped, clipped to the geoBoundaries PAK ADM0 outline (657 points) so the border, not a rectangle, decides coverage.
- The builder now takes `--country` and a `COUNTRIES` table (India 2026-10-09, Pakistan 2026-12-03); each bundle records its own country code, snapshot date and source.
- `clinic_dataset.py` is a per-country set: `COUNTRIES` names which bundles ship, `for_point(lat, lon)` returns the bundle whose outline covers the point (or None), `get_dataset(country)` loads one, and `search()` searches only the covering bundle. `covers()` stays as a thin "any bundle" check. `geolocation_service` asks `for_point` instead of assuming India.
- Tests: a Lahore point answers from the Pakistan snapshot with the live tier down and carries that bundle's date, Amritsar resolves to India and Lahore to Pakistan, and London reads no bundle and stays a 503.
- Verification: `ENVIRONMENT=production pytest -q` 125 passed; ruff clean; `scripts/security_audit.py` 33 passed.

## 2026-12-23 Bundled snapshots: Pakistan only
- The bundled snapshot set now ships Pakistan alone. `backend/data/india_health_facilities.json.gz` and the India row in `clinic_dataset.COUNTRIES` are deleted at the owner's decision (2026-12-23); the builder keeps its India recipe, so rebuilding it is a bundle plus a row and no new code.
- Coverage, attribution and the `data_snapshot` date now come from the one bundle that can answer. A point outside Pakistan never reads a bundle: the live tier is the only source there, so an empty answer is final and a failure is a 503.
- Tests updated to match: Lahore resolves from the Pakistan snapshot with the live tier down, Amritsar (across the border) and London get no bundle.
- The builder now drops a dental practice from the dermatology tier even when it is tagged dermatology or only says "cosmetics": six rows were dropped from the Pakistan bundle this way (Sherwani Dental Associates, Al Mairah Dental and Cosmetics Clinic, Zia Dental Care & Aesthetics, Messiah dental care and aesthetics, Everest Dental and Aesthetics Lounge, Manji Dental & Healthcare Centre), while names that also say skin, derma, venereology or trichology stay. Pakistan: 74 -> 71 dermatology rows, general fill unchanged at 33.

## 2026-12-23 Pakistan bundle rebuilt from Overpass instead of the HDX export
- One country-wide Overpass query (bbox 23.4,60.4,37.3,78.0, `nwr[healthcare]` plus `nwr[amenity~^(clinic|doctors|hospital)$]`, `out center tags`, timeout 180 s) answered by overpass-api.de in 8.9 s on 2026-12-23T23:29Z: 30,917 elements, 30,155 of them named, 10.5 MB raw. The raw response is not committed; it is reproducible from the query above.
- Fed through the same builder (same filters, same dental guard, same PAK ADM0 clip) it produced 327 dermatology rows and 80 general-fill rows, against 71 and 33 from the HDX export. Nine dental false positives were dropped.
- The extra rows are mostly smaller towns: the top-12 lists for Karachi and Lahore are identical between the two bundles, Multan goes 0 -> 1 and Peshawar 1 -> 2, and the other six cities match. More coverage, same top results, so the Overpass bundle ships.
- Completeness: the response carried no Overpass `remark` and no timeout warning, 30,917 elements (30,029 named, 30,155 usable after the name fallbacks), against the 5,234 health features the HDX export held for the same country and the same tags. OSM base timestamp `2026-12-23T17:57:33Z`. One country-wide query finished cleanly, so no per-province split was needed.
- Bundle metadata now records `source` (Overpass extraction), `snapshot` (2026-12-23, the extraction date), `extracted_at` (`2026-12-23T23:29Z`), `osm_base` (`2026-12-23T17:57:33Z`) and `raw_features` (30,155, the count before any filtering), so the completeness claim stays checkable. The builder takes `--source`, `--snapshot`, `--extracted-at` and `--osm-base`, and still defaults to the HDX export in `COUNTRIES`.

## 2026-12-24 Snapshot first for a covered point
- Live report: a clinic search on the deployed site took over 20 s and only then answered from the snapshot, because the live Overpass tier was tried first for every point. `search()` now asks `clinic_dataset.for_point(lat, lon)` first: a covered point returns the bundle's rows immediately (in-process, no network) with `source: snapshot`, the bundle's date and its ODbL attribution. The live tier is asked only when the bundle has nothing within the radius, so a covered city is fast and an uncovered place still gets a live try. Outside every bundle nothing changed: the live tier is the only source.
- `_with_snapshot_fill` and `SNAPSHOT_FILL_BELOW` are deleted: topping up a thin live answer is pointless once the bundle has already answered first. The 30 s `CLINIC_BUDGET_SECONDS` and the Overpass cache and circuit breaker stay, and now bound only the live path.
- Tests: a covered point answers from the bundle without touching the live tier, a covered point with an empty bundle falls to the live tier, and the live-only path is tested from London.

## 2026-12-25 Clinic finder moved to Google Places (New)
- Owner decision: replace the OpenStreetMap clinic search with Google Places. Two product calls came with it: no phone number in the list (Enterprise SKU) and no embedded map (Places data must be shown on a Google map).
- `backend/src/services/places_service.py` is the only clinic source: one Text Search (New) call, circle restriction at the requested radius (max 50 km), `maxResultCount: 20`, field mask `places.id,displayName,formattedAddress,location,types,googleMapsUri`. Billing is the highest field in the mask, so the mask stays on Pro; `nationalPhoneNumber`, `rating`, `websiteUri` and `regularOpeningHours` are never requested.
- Deleted, not left inert: `geolocation_service.py` (Overpass tier, mirrors, circuit breaker, snapshot merge), `clinic_dataset.py`, `backend/data/pakistan_health_facilities.json.gz`, `scripts/build_clinic_dataset.py`, `tests/test_geolocation.py`, `frontend/src/clinicSearch.js`, and the map/pin code in `Clinics.jsx` with its CSS.
- `places_usage.py` counts calls per UTC month in Supabase (`places_usage` table: `month text primary key, calls int, updated_at`). The counter fails open (a Supabase error counts as 0 and the search runs), and the read-modify-write can undercount simultaneous searches; it is a guard, not a ledger. `PLACES_MONTHLY_CAP` defaults to 32,000, under the 35,000 India Text Search Pro allowance, with a warning at 80%.
- No caching: `/clinics` lost its `s-maxage` header and the browser lost its 10-minute session cache, because Google's terms allow storing a place ID indefinitely and coordinates for 30 days, but not caching names or addresses.
- `lat`/`lon` are now validated (`ge`/`le`): an out-of-range coordinate used to reach the map provider and come back as "the map data service is busy". Failures return 200 with `status: unavailable` and `reason` in `quota`/`google_error`/`unreachable`/`not_configured`.
- Live measurements 2026-12-25 (Places API, Pro mask): Nashik 0.31 s / 5 results, Lahore 0.28 s / 5 results. Same day, the Overpass path took 13-18 s and returned 2 clinics for Nashik.
- Remaining: the official Google logo asset for the attribution line, the Supabase table above, and `GOOGLE_MAPS_API_KEY` on the backend project.

## 2026-12-24 Bundled snapshots: Pakistan only (again)
- The bundled set is Pakistan alone again: `backend/data/india_health_facilities.json.gz` and the India row in `clinic_dataset.COUNTRIES` are deleted. The builder keeps its India recipe, so rebuilding is an export plus a row, no new code.
- Trade-off to keep in view: a point outside Pakistan is live-only. When the public Overpass mirrors are down, that search is a 503, and inside Pakistan the bundle answers instantly. That asymmetry is exactly why the India bundle was restored on 2026-12-23 in the first place.
- Tests: Lahore answers from the Pakistan bundle, Amritsar and Nagpur get no bundle, Nashik goes to the live tier with `snapshot: None`, London stays live-only.

## 2026-12-24 The thin-bundle top-up gets a 2.5 s leash
- Live report: Lahore 2.71 s and Multan 11.98 s against the deployed API while Karachi answered in 0.23 s. The thin-bundle top-up was waiting on the live tier's whole budget before answering, so a city with one or two bundled rows was slow again.
- `SNAPSHOT_TOPUP_SECONDS = 2.5`: when the bundle has rows but fewer than 12, the live top-up is given at most 2.5 s. The bundle's rows are returned regardless; a top-up that misses the deadline neither delays nor changes the answer. A full bundle still answers alone, and an empty bundle still falls through to the live tier with the normal budget.
- Tests: a one-row bundle (Multan) answers in under the leash with the top-up failing, and a full bundle (Lahore) never calls the live tier.

## 2026-12-25 Phase 1 — open-source licensing + deployment correctness
- Owner decisions: real users ke liye product, open-source. Code Apache-2.0 (`LICENSE`); trained weights CC BY-NC 4.0 non-commercial with HAM10000 attribution (`NOTICE`); `MODEL_CARD.md` added (intended use, metrics, limitations, validation/regulatory gates). Commercial use of current weights is blocked by HAM10000 terms.
- `/health` now reports `model_version`, `model_mode`, `active_members`, `expected_members`, `degraded`; compact/unavailable => `status: "degraded"`. README compact-mode warning replaced with health-based verification; metrics apply only to `model_mode: "full_ensemble"`.
- Still gated before real-user triage claims: external phone-photo/skin-tone validation, prospective clinical evaluation, privacy consent/retention/deletion, distributed rate limiting, regulatory pathway. Production prediction smoke test (`save_to_cloud=false`) is part of this phase's verification.

## 2026-12-25 Selective-INT8 worker (scan restoration)
- Root cause of broken scan: production ran compact EVA02-INT8-only until commit d936d0a (2026-12-22) bundled all three fp32-config members into Vercel. Full ensemble then measured ~88 s/prediction on Vercel and OOM-killed on the Railway Free worker (512 MB RAM, idle 449-471 MB, peak 521 MB, 502/504 on authenticated predictions, 2026-12-25).
- INT8 evaluation on the exact held-out split (n=1,975, lesion-disjoint, same TTA/temperature/threshold): all-INT8 best (ConvNeXt dyn + EffNet static + EVA02) acc 0.8370 / macro F1 0.7135 / mel recall 0.8429; selective (ConvNeXt dyn INT8 + EffNet fp32 + EVA02 INT8) acc 0.8294 / macro F1 0.7127 / mel recall 0.8691 / AUC 0.9489. Both FAIL the pre-set <=0.01-drop gate on macro F1 (-0.0497 selective); rare-class recall (df 0.27, akiec 0.50) drives the drop. Static ConvNeXt collapsed (solo mel recall 0.0, n=250); EffNet INT8 hurt mel recall in both forms.
- Owner decision 2026-12-25 after seeing exact numbers: deploy selective (beats compact EVA02-only acc 0.7706 / macro F1 0.6594 / mel 0.8639 on every metric), compact fallback if production smoke fails. Worker image quantizes ConvNeXt at build time and fails the build unless output SHA-256 equals the evaluated artifact; `/health` reports `full_ensemble_selective_int8` / `dermassist-v3-ensemble-selint8` (DEC-020). Selective metrics are recorded in MODEL_CARD.md; fp32 metrics must not be claimed for production.
- Open: production smoke latency/memory after deploy; lazy-loading fp32 exact ensemble as post-viva work; viva 2026-12-28.
- Speed (2026-12-25): occlusion heatmap measured 6.9 s of 10.0 s compact prediction on 1 CPU; frontend now calls `/predict?generate_summary=false&include_heatmap=false&save_to_cloud=true`, result page fetches `POST /heatmap` after showing the prediction, and the Groq summary is generated lazily at PDF download via `/clinical-summary`. Prediction maths unchanged; abstention guidance still comes from /predict.
