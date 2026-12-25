# DermAssist AI

[![CI Checks](https://github.com/ashhal-kaleem/ai-derm-assistant/actions/workflows/backend-tests.yml/badge.svg)](https://github.com/ashhal-kaleem/ai-derm-assistant/actions/workflows/backend-tests.yml)

Open-source skin-lesion screening assistant trained on the HAM10000
benchmark, being developed toward a free, non-commercial product for real
users.

**Live demo:** [ai-derm-assistant.vercel.app](https://ai-derm-assistant.vercel.app)
· API health: [ai-derm-assistant-api.vercel.app/health](https://ai-derm-assistant-api.vercel.app/health)

Take a photo with the in-page camera (or upload one, with optional age, sex,
and anatomical site) and get a calibrated 7-class prediction, a risk tier,
and an occlusion-sensitivity heatmap **together in one response**, plus a
plain-language educational summary in the downloadable PDF report and an
area-specific nearby-clinic finder with directions. Code is Apache-2.0; the
trained weights are CC BY-NC 4.0 (non-commercial) — see [NOTICE](NOTICE) and
[MODEL_CARD.md](MODEL_CARD.md).

> **Medical notice:** DermAssist AI is currently an educational and
> preliminary screening tool only. It is not a medical device, is not
> approved by the FDA, CE, or any other regulator for diagnosis or triage,
> and does not replace an in-person examination by a certified
> dermatologist. Any suspicious or changing lesion must be examined in
> person. Real-user triage claims are gated on external phone-photo and
> skin-tone validation, prospective clinical evaluation, privacy controls,
> and a regulatory pathway — see [MODEL_CARD.md](MODEL_CARD.md).

## Model

The validated model (`dermassist-v3-ensemble`) is a three-member ONNX
ensemble. Each member takes the image plus 19 metadata features
(age, sex, anatomical site):

| Member | Input | Precision |
|---|---|---|
| ConvNeXt-V2-Tiny | 384×384 | fp32 |
| EfficientNetV2-S | 384×384 | fp32 |
| EVA02-Small | 336×336 | dynamic INT8 |

Inference uses shades-of-gray colour constancy, 4-view test-time augmentation
(identity, hflip, vflip, transpose), temperature scaling (T = 0.5973), and a
melanoma decision threshold of 0.34 chosen on the calibration split. Classes:
`akiec`, `bcc`, `bkl`, `df`, `mel`, `nv`, `vasc`. Training used a
lesion-disjoint train/val/cal/test split (seed 2026), so no lesion appears in
more than one split. Training, ONNX export, parity, and INT8 quantization code
is in [`training/v3/`](training/v3/README.md); the exact inference config is
[`backend/checkpoints/v3/model_v3.json`](backend/checkpoints/v3/model_v3.json).

### Measured performance (full ensemble, backend configuration)

Held-out test split, 1,975 images, EVA02 INT8 + 4-view TTA + temperature +
0.34 melanoma threshold — i.e. the configuration the backend serves when all
three members are present:

| Metric | Value |
|---|---|
| Accuracy | 0.8359 |
| Balanced accuracy | 0.7536 |
| Macro F1 | 0.7624 |
| Melanoma recall (at 0.34 threshold) | 0.8534 |
| Malignant AUC | 0.950 |

Without the melanoma threshold (plain argmax) accuracy is 0.8557, macro F1
is 0.7722, and ECE is 0.0289, but melanoma recall is lower; the threshold
trades overall accuracy for catching more melanomas.

> **Which configuration is serving?** The metrics above are for the full
> three-member ensemble only. Do not infer a deployment's configuration
> from this README: `GET /health` reports `model_version`, `model_mode`
> (`full_ensemble`, `full_ensemble_selective_int8`, `compact`, `worker`, or
> `unavailable`), `active_members`, `expected_members`, and `degraded`.
> Prediction responses also carry `model_version`.

### Serving variants, measured on the same held-out split

Free hosting could not hold the full ensemble: on Vercel it took ~88 s per
prediction, and on a 512 MB Railway worker it was OOM-killed during
inference (idle memory 449–471 MB of 512 MB). INT8 variants were therefore
evaluated on the full 1,975-image test split against a pre-set gate
(macro F1 ≥ 0.7524, melanoma recall ≥ 0.8434, accuracy ≥ 0.8259), and every
candidate that reached a host had to pass a production smoke test before
serving. Results at the 0.34 melanoma threshold:

| Variant | Weights | Accuracy | Macro F1 | Melanoma recall | Malignant AUC | Outcome |
|---|---:|---:|---:|---:|---:|---|
| Full ensemble (validated config) | 222.5 MB | 0.8359 | 0.7624 | 0.8534 | 0.950 | Lab reference; too heavy for free hosts |
| Selective INT8 (ConvNeXt INT8 + EffNet fp32 + EVA02 INT8) | 139.4 MB | 0.8294 | 0.7127 | 0.8691 | 0.9489 | Gate failed on macro F1; smoke test OOM-killed at 452/512 MB idle |
| All-INT8 (ConvNeXt dyn + EffNet static + EVA02) | 81.6 MB | 0.8370 | 0.7135 | 0.8429 | 0.9467 | Gate failed; not deployed |
| **Compact EVA02-S INT8 only (production today)** | **30.2 MB** | **0.7706** | **0.6594** | **0.8639** | **0.9323** | **Serving; `/health` reports `model_mode: "compact"`, `degraded: true`** |

The compact variant keeps melanoma recall close to the ensemble but is
weaker on rare classes (macro F1 0.6594 vs 0.7624) — that trade-off is
stated, not hidden: production health and prediction responses name the
compact model version. A two-member EffNet-fp32 + EVA02 variant measured
accuracy 0.8066 / macro F1 0.6891 / melanoma recall 0.8639 offline and is
the next candidate, behind the same smoke-test gate. Full evaluation
detail is in [MODEL_CARD.md](MODEL_CARD.md); the deployment story is in
[`docs/worker-deployment.md`](docs/worker-deployment.md).

Production scan latency (compact, heatmap inline, synthetic smoke image,
2026-12-25) measured 13.3 s warm; free-tier CPU variance means cold or
busy scans can take materially longer. The scan page warms the backend on
mount, uploads are shrunk to 1024 px before sending, and the Groq summary
is generated lazily at PDF-download time so it never blocks a scan.

## Architecture

```
React + Vite frontend (Vercel)
        │  HTTPS / JSON + multipart upload
        ▼
FastAPI backend (Vercel serverless, Python 3.12)
  ├─ ONNX Runtime inference (compact EVA02 INT8 in production;
  │  full ensemble / selective INT8 / remote worker supported)
  ├─ Groq educational summary, lazy at PDF time (static fallback)
  ├─ Supabase Postgres + Storage (scan records)
  ├─ Clinic fallback: bundled Pakistan OSM snapshot + live Overpass
  └─ ReportLab PDF report generation

Clinic search runs in the browser first: Photon (dermatology names to
25 km) and Overpass (everything within 10 km) in parallel, whichever
answers first renders immediately and the merged list replaces it;
results are cached 10 minutes per ~1 km area. The backend `/clinics`
snapshot tier is the last fallback. The camera is a fixed
full-viewport portion on laptop and mobile (no page scroll), and the
capture is cropped to exactly the framed portion. The frontend has no
login/history screens; routes are `/`, `/scan`, `/result`, `/clinics`,
`/about`. Motion is a CSS layer that fully disables itself under
`prefers-reduced-motion`.
```

Backend layering: `api/` (routes, schemas) → `services/` (inference, history,
feedback, geolocation, report, Groq) → `domain/` (calibration, knowledge
cards, models) → `infrastructure/` (ONNX engine, preprocessing, explainability,
Supabase client). See [`docs/architecture.md`](docs/architecture.md) and
[`docs/PRD.md`](docs/PRD.md).

Safety and abuse controls in the backend: image quality gating (size,
sharpness, contrast) with structured 400 responses, magic-byte upload
validation with a 4 MB cap, per-IP rate limiting (10/min on `/predict` and
`/clinical-summary`), one prediction at a time with a bounded queue, admin
routes that fail closed without `ADMIN_API_KEY`, locked-down CORS, security
headers, and request-id access logs that never log bodies or query strings.

## API

| Endpoint | What it does |
|---|---|
| `GET /health` | Status, ONNX loaded, exact `model_version`/`model_mode`/`active_members`/`degraded`, Groq/Supabase configured flags |
| `POST /predict` | Image + optional age/sex/site → calibrated probabilities, risk tier, and heatmap in one response. Query flags: `include_heatmap` (default true), `generate_summary` (frontend sends false; summary is lazy), `save_to_cloud` |
| `POST /heatmap` | Standalone occlusion heatmap for an image + target class (explainability only; never changes the prediction) |
| `POST /clinical-summary` | Plain-language educational summary for a result |
| `POST /report` | PDF report for a result |
| `GET/POST /history`, `GET /history/lesions`, `GET /history/{lesion_id}` | Longitudinal lesion history (Supabase Auth) |
| `GET /clinics` | Backend clinic fallback: bundled Pakistan OSM snapshot topped up from live Overpass (the page's primary search is browser-side Photon + Overpass in parallel) |
| `GET /geocode` | Typed-place resolution for the clinic finder (Nominatim, Photon fallback) |
| `POST /feedback`, `GET /feedback/summary` | Result feedback; summary is admin-only |

## Run it locally

Prerequisites: Python 3.12, Node 20, and [Git LFS](https://git-lfs.com/)
(the `.onnx` weights are LFS objects, ~213 MB total).

```bash
git clone https://github.com/ashhal-kaleem/ai-derm-assistant.git
cd ai-derm-assistant
git lfs pull

# Backend
cd backend
uv venv && source .venv/bin/activate
uv pip install -r pyproject.toml -r requirements-dev.txt
cp .env.example .env   # fill in Groq / Supabase values, or leave blank to run without them
uvicorn src.api.main:app --port 8000 --reload

# Frontend (second terminal)
cd frontend
npm ci
cp .env.example .env   # VITE_API_BASE_URL=http://localhost:8000 for local backend
npm run dev            # http://localhost:5173
```

Without `GROQ_API_KEY` the summary falls back to static knowledge cards;
without Supabase configuration, history/auth features are unavailable but
prediction still works. `GET /health` reports which integrations are
configured.

### Tests

```bash
cd backend && python -m pytest -q          # 130 test functions
python ../scripts/security_audit.py        # from backend/, PYTHONPATH=.
cd frontend && npm run lint && npm run build
```

CI (`.github/workflows/backend-tests.yml`, badge above) runs the backend
tests with real LFS weights, the security audit, ruff, and the frontend
production build on pushes to `main`/`Dev` and on pull requests. Note the
local suite needs `git lfs pull` first: with LFS pointer files instead of
weights, the model-loading tests fail locally while passing in CI.

## Deployment status

Frontend and backend both run on Vercel free tier. As of 2026-12-25 the
production backend serves the **compact EVA02-S INT8** variant
(`model_version: dermassist-v3-ensemble-compact-eva02_small`,
`model_mode: "compact"`, `degraded: true`, Groq and Supabase configured),
verified against the live `/health` endpoint that day. A Railway worker
deployment of the selective-INT8 variant exists but is not wired into
production: it failed its smoke test on memory, and production was
restored to compact rather than shipping a scan that dies. Multi-member
serving returns only behind a passing production smoke test.

`GET /health` remains the source of truth for any deployment — read it
there rather than trusting a status written here, which goes stale as
soon as an environment changes. The full-ensemble metrics above describe
a deployment only when its `/health` says `model_mode: "full_ensemble"`
and `degraded: false`.

## Clinic data

The clinic finder is area-specific: with location permission it searches
around the visitor's actual position (cached/network fix first, accuracy
shown, IP fallback clearly labelled approximate), lists places
**nearest-first within 10 km**, shows a "no dermatologist listed within
10 km" note when that is the truth, and lists the nearest dermatologists
out to 25 km below. Directions open Google Maps with the visitor's exact
location as origin and the clinic's name + address as destination — never
a bare pin. A typed place is resolved through the backend `/geocode`
(Nominatim first, Photon fallback); one known gap is that typed
"UET Lahore" currently geocodes to the Ramnagar/Faisalabad campus because
the main campus is absent from both geocoders' candidate lists.

Search tiers, fastest honest answer first:

| Tier | Source | Notes |
|---|---|---|
| Browser, parallel | [Photon](https://photon.komoot.io/) name searches (skin/derma/hospital/clinic…) to 25 km **and** [Overpass](https://wiki.openstreetmap.org/wiki/Overpass_API) `around:10km` | Both start together; first answer renders immediately with a "still checking" status, merged final list replaces it. Measured near Manawan, Lahore (2026-12-25): Photon ~5.5 s, Overpass ~6.3 s, so parallel + progressive replaced a 12–25 s sequential stack. Results cached 10 min per ~1 km area |
| Backend fallback | `GET /clinics`: bundled Pakistan snapshot (`backend/data/pakistan_health_facilities.json.gz`, OSM extract 2026-12-23) topped up from live Overpass when thin | Only when both browser tiers return nothing. `data_snapshot` carries the bundle date; a failure is a 503 with the reason, never a fake empty area |

Data is OpenStreetMap-derived: © OpenStreetMap contributors, ODbL 1.0,
attributed with every result. No third-party places provider and no API
key: Google Places would give richer Pakistan clinic data (5,000 free
Nearby Searches/month at Pro fields) but requires a billing account with
a card, which this project deliberately does not use; it is the
documented upgrade path if that ever changes, with OSM as fallback.

A place is badged a dermatologist from its OSM tags **and** name, and the
name rules drop dental, eye, ENT, homeopathy, physiotherapy and
veterinary names, so a dental centre tagged dermatology in OSM is never
shown as a skin doctor.

## Limitations

- Trained on HAM10000 dermatoscopic images; performance on ordinary phone
  photos, and across skin tones under-represented in HAM10000, is not
  validated.
- Production currently serves the compact single-member variant. Its
  measured metrics are in the serving-variants table above (macro F1
  0.6594, rare-class recall is the weak point); the full-ensemble numbers
  apply only when `/health` reports `model_mode: "full_ensemble"`.
- Scan latency on free hosting is variable: ~13 s warm measured, cold or
  busy scans can take much longer. The heatmap is occlusion-based
  explainability, not evidence of where disease is.
- No external, prospective, phone-photo, or skin-tone-stratified validation
  has been done yet; internal held-out metrics are not clinical validation.
- The educational summary is generated text (Groq) with a static fallback; it
  is not reviewed by a clinician per request.
- Rate limiting and the prediction queue are in-process; they do not span
  multiple instances.

## Repository layout

```
backend/    FastAPI API, ONNX inference, tests, checkpoints/v3 (Git LFS)
frontend/   React + Vite UI (home, scan/camera, result, clinics, about)
training/   v3 ensemble training, ONNX export, parity, INT8 quantization
docs/       PRD, architecture, Supabase schema
scripts/    security audit, Supabase backup, endpoint benchmark
```

## License

Licensing is split by artifact — read [NOTICE](NOTICE) with
[LICENSE](LICENSE) and [MODEL_CARD.md](MODEL_CARD.md):

- **Source code:** Apache License 2.0. Use, modify, and redistribute,
  including commercially, under that license.
- **Model weights** (`backend/checkpoints/`, the `.onnx` files): **CC BY-NC
  4.0, non-commercial only**, because they were trained on HAM10000
  (Tschandl, Rosendahl & Kittler, 2018; dataset DOI 10.7910/DVN/DBW86T).
  A paid app/API or other commercial deployment using these weights is not
  permitted; commercial use needs permission from the dataset rights
  holders or retraining on commercially licensed data. The Apache-2.0 code
  license does not relax the weights restriction.
- **HAM10000 dataset:** not redistributed here; it remains under its own
  CC BY-NC 4.0 terms.
- **Clinic/map data:** © OpenStreetMap contributors, ODbL 1.0, attributed
  with every result.
