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
plain-language educational summary on the result page (reused in the
 downloadable PDF report) and an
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
| **Full ensemble via the inference worker (production today)** | **222.5 MB on the worker** | **0.8359** | **0.7624** | **0.8534** | **0.950** | **Serving since 2026-12-26; `/health` reports `model_mode: "worker"`, `degraded: false`** |
| Full ensemble, in-process | 222.5 MB | 0.8359 | 0.7624 | 0.8534 | 0.950 | Lab reference; too heavy for the Vercel function |
| Selective INT8 (ConvNeXt INT8 + EffNet fp32 + EVA02 INT8) | 139.4 MB | 0.8294 | 0.7127 | 0.8691 | 0.9489 | Gate failed on macro F1; smoke test OOM-killed at 452/512 MB idle |
| All-INT8 (ConvNeXt dyn + EffNet static + EVA02) | 81.6 MB | 0.8370 | 0.7135 | 0.8429 | 0.9467 | Gate failed; not deployed |
| Compact EVA02-S INT8 only (served 2026-12-08 to 2026-12-22, restored 2026-12-25 to 2026-12-26) | 30.2 MB | 0.7706 | 0.6594 | 0.8639 | 0.9323 | Not serving; kept as the documented fallback (`model_mode: "compact"`, `degraded: true`) |

The compact variant keeps melanoma recall close to the ensemble but is
weaker on rare classes (macro F1 0.6594 vs 0.7624). It is no longer what
production serves: since 2026-12-26 the backend delegates to the inference
worker and `/health` reports `model_mode: "worker"` with `degraded: false`.
Prediction responses still name the exact model version that answered, so a
scan can never be attributed to the wrong configuration. A two-member EffNet-fp32 + EVA02 variant measured
accuracy 0.8066 / macro F1 0.6891 / melanoma recall 0.8639 offline and is
the next candidate, behind the same smoke-test gate. Full evaluation
detail is in [MODEL_CARD.md](MODEL_CARD.md); the deployment story is in
[`docs/worker-deployment.md`](docs/worker-deployment.md).

Production scan latency, measured 2026-12-26 with the full ensemble through
the worker (1024 px test image, heatmap inline, Supabase save): 6.2-6.7 s
per scan. The same request took 10.85 s on the compact in-process
configuration the day before, and 3.95 s without the heatmap. The worker
itself answers `/infer` in 3.3-3.9 s, and a cold worker (container restart)
is ready in about 16-21 s, so the first scan after the Space has been idle
pays that once. The scan page warms the backend on mount, uploads are
shrunk to 1024 px before sending, and the Groq summary is fetched in the
background after the result renders (the same text is reused in the PDF),
so it never blocks a scan.

## Architecture

```
React + Vite frontend (Vercel)
        │  HTTPS / JSON + multipart upload
        ▼
FastAPI backend (Vercel serverless, Python 3.12)
  ├─ Inference: full three-member ensemble via the Hugging Face Space
  │  worker (POST /infer, bearer token); in-process ONNX Runtime still
  │  supports compact EVA02 INT8 and selective INT8 as fallbacks
  ├─ Groq educational summary, background fetch after the result
  │  renders, reused in the PDF (static fallback)
  ├─ Supabase Postgres + Storage (scan records)
  ├─ Clinic finder: Google Places (New) Text Search, one call per search
  └─ ReportLab PDF report generation

Clinic search is one backend call to Google Places (New) Text Search
with a circle around the visitor: no browser-side map queries, no tier
ladder, no cache. The list shows dermatology names first, then other
clinics, split at 10 km with the nearest skin doctors up to 25 km below. The camera is a fixed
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
| `GET /clinics` | Nearby skin clinics from Google Places (New) Text Search, Pro field mask, monthly cap guard; a Google failure or an exhausted allowance is a 200 with `status: unavailable` and a reason |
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

Frontend and backend both run on Vercel free tier. Since 2026-12-26 the
production backend delegates inference to a Hugging Face Space worker
that serves the **full three-member ensemble**
(`model_version: dermassist-v3-ensemble-worker`,
`model_mode: "worker"`, `degraded: false`, Groq and Supabase configured),
verified against the live `/health` endpoint. Measured that day: a scan
with the heatmap inline takes 6.2-6.7 s warm; a cold worker is ready in
about 16-21 s, and a keep-warm CI job pings it every 10 minutes. The
compact EVA02-S INT8 configuration is the documented fallback: removing
the worker URL returns production to it (`model_mode: "compact"`,
`degraded: true`). Nothing runs on Railway or Render; both were tried
on 2026-12-25 and removed after their smoke tests failed on memory and
exhausted free hours. Detail in
[`docs/worker-deployment.md`](docs/worker-deployment.md).

`GET /health` remains the source of truth for any deployment — read it
there rather than trusting a status written here, which goes stale as
soon as an environment changes. The full-ensemble metrics above describe
a deployment only when its `/health` says `model_mode: "full_ensemble"`
or `"worker"` (the same three members, served by the inference worker)
with `degraded: false`.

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

| Step | Source | Notes |
|---|---|---|
| 1 | Google Places (New) Text Search, circle around the visitor | One call, `maxResultCount: 20`, field mask `places.id, displayName, formattedAddress, location, types, googleMapsUri` (Text Search Pro). Measured 2026-12-25: Nashik 0.31 s, Lahore 0.28 s |
| 2 | Same list, ranked in the API | Dermatology names first (skin/derma/cosmetolog/aesthet/laser in the name), then other clinics, each nearest first; the page splits at 10 km and shows the nearest skin doctors up to 25 km below |

No phone number and no rating are requested: both are Enterprise-tier
fields, and asking for either moves the whole call off the Pro tier
(5,000 free calls/month globally, 35,000 with India pricing) onto the
Enterprise tier (1,000 / 7,000). The monthly counter in
`places_usage` stops the search before the cap is crossed, and a failure
or an exhausted allowance comes back as an empty list with a reason and
a Google Maps search link, never as a stale list.

Results are Google Places data: "Powered by Google" is printed under the
list. Places content is not cached (the terms allow storing a place ID
and coordinates, not names or addresses), so every search is one call.

## Limitations

- Trained on HAM10000 dermatoscopic images; performance on ordinary phone
  photos, and across skin tones under-represented in HAM10000, is not
  validated.
- Production serves the full ensemble through the Hugging Face Space
  worker; the compact single-member variant is only the fallback. Each
  configuration's measured metrics are in the serving-variants table
  above, and `/health` (`model_mode`, `degraded`) says which one a
  deployment is actually running — never attribute one variant's
  numbers to another.
- Scan latency on free hosting is variable: 6.2-6.7 s warm measured
  2026-12-26 through the worker, but a cold worker adds roughly
  16-21 s once, and busy periods can take longer. The heatmap is occlusion-based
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
