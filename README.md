# DermAssist AI

[![CI Checks](https://github.com/ashhal-kaleem/ai-derm-assistant/actions/workflows/backend-tests.yml/badge.svg)](https://github.com/ashhal-kaleem/ai-derm-assistant/actions/workflows/backend-tests.yml)

Open-source skin-lesion screening assistant trained on the HAM10000
benchmark, being developed toward a free, non-commercial product for real
users. Upload a lesion image (with optional age, sex, and anatomical site)
and get a calibrated 7-class prediction, a risk tier, an
occlusion-sensitivity heatmap, a plain-language educational summary, a PDF
report, and a nearby-clinic finder. Code is Apache-2.0; the trained weights
are CC BY-NC 4.0 (non-commercial) — see [NOTICE](NOTICE) and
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

The production model (`dermassist-v3-ensemble`) is a three-member ONNX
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
> (`full_ensemble`, `compact`, `worker`, or `unavailable`),
> `active_members`, `expected_members`, and `degraded`. A `compact`
> deployment (a subset of members, e.g. only EVA02-S INT8) has no validated
> metrics, reports `degraded: true`, and its `model_version` says so
> (e.g. `dermassist-v3-ensemble-compact-eva02_small`). Prediction responses
> also carry `model_version`.

Measured latency for the full ensemble with heatmap was ~6.4 s per prediction
on 2 CPU cores (peak RAM 439 MB). Production latency is whatever the live
deployment measures; it is not claimed here.

## Architecture

```
React + Vite frontend (Vercel)
        │  HTTPS / JSON + multipart upload
        ▼
FastAPI backend (Vercel serverless, Python 3.12)
  ├─ ONNX Runtime inference (v3 ensemble / compact INT8 / remote worker)
  ├─ Groq educational summary (static knowledge-card fallback)
  ├─ Supabase Auth + Postgres + Storage (scan history)
  ├─ Clinic search: OpenStreetMap Overpass, plus a bundled Pakistan snapshot (cached)
  └─ ReportLab PDF report generation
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
| `POST /predict` | Image + optional age/sex/site → calibrated probabilities, risk tier, heatmap, summary |
| `POST /clinical-summary` | Plain-language educational summary for a result |
| `POST /report` | PDF report for a result |
| `GET/POST /history`, `GET /history/lesions`, `GET /history/{lesion_id}` | Longitudinal lesion history (Supabase Auth) |
| `GET /clinics` | Nearby dermatology clinics from OpenStreetMap Overpass, with a bundled Pakistan snapshot answering first inside Pakistan |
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
cd backend && python -m pytest -q          # 53 test functions
python ../scripts/security_audit.py        # from backend/, PYTHONPATH=.
cd frontend && npm run lint && npm run build
```

CI (`.github/workflows/backend-tests.yml`) runs the backend tests, the
security audit, ruff, and the frontend lint + build on pushes to `main`/`Dev`
and on pull requests.

## Deployment status

The backend runs on Vercel. `GET /health` on a deployment is the source of
truth for that deployment: it reports the exact model configuration serving
(`model_mode`, `active_members`, `degraded`), whether the ONNX model loaded,
and whether Groq and Supabase are configured. Read it there rather than
trusting a status written here, which goes stale as soon as an environment
changes. The full-ensemble metrics above describe a deployment only when its
`/health` says `model_mode: "full_ensemble"` and `degraded: false`.

The deployed hostnames are not listed in this repository on purpose; take them
from the Vercel project.

## Clinic data

`/clinics` answers from the live OpenStreetMap Overpass tier, with a bundled
Pakistan snapshot in front of it inside Pakistan. There is no third-party places
provider and no key to configure.

| | |
|---|---|
| Live source | [OpenStreetMap Overpass](https://wiki.openstreetmap.org/wiki/Overpass_API), dermatology tags first and then general practice / family clinic names, `around:radius,lat,lon` |
| Licence | Data is OSM-derived: © OpenStreetMap contributors, ODbL 1.0, printed with every result |
| Bundled snapshot | `backend/data/pakistan_health_facilities.json.gz`, an ODbL extract of OpenStreetMap pulled straight from the Overpass API for the whole country (extracted 2026-12-23). A point inside Pakistan answers from the bundle first when the bundle has a full list; a thin bundle is topped up from the live tier within a 2.5 s deadline and merged when it arrives, and a bundle with nothing in the radius falls through to the live tier alone. `data_snapshot` carries the bundle's date |

Pakistan is the only country that ships a bundle today. Which countries ship is
the `COUNTRIES` table in `backend/src/services/clinic_dataset.py`, and adding one
is a bundle from the builder plus a row there. A covered point starts from its
bundle in microseconds and pays for the live tier only when the bundle is thin
or empty. A point outside every bundle never reads one: the live tier is the
only source there, so its empty answer is final and its failure is an outage,
which is the cost of shipping one country's bundle rather than two. A failure is never reported as an empty area: when no mirror
can answer, the route returns 503 with the reason (busy, broken or unreachable)
and the page says the map service is unavailable rather than "no skin doctors
here".

A place is badged a dermatologist from its OSM tags and name, and the name rules
drop eye, dental, homeopathy, Ayurveda, physiotherapy and veterinary names, so an
eye hospital is never shown as a skin doctor.

One radius per request: the page asks for the widest the API allows (50 km), there
is no widening ladder, and the response carries the radius the results came from
(`radius_km`). There is no radius control: every card shows its own distance, and
the only thing the visitor chooses is the place, their own or a town typed into
the field. A refused location or an empty result still leaves the map and the
place field usable.

A typed place is resolved by Nominatim first, with Photon as the fallback when
Nominatim refuses or cannot answer. Both are free OpenStreetMap geocoders and
neither needs a key.

## Limitations

- Trained on HAM10000 dermatoscopic images; performance on ordinary phone
  photos, and across skin tones under-represented in HAM10000, is not
  validated.
- Any compact (subset-of-members) deployment has no validated metrics; the
  full-ensemble numbers apply only when `/health` reports
  `model_mode: "full_ensemble"`.
- No external, prospective, phone-photo, or skin-tone-stratified validation
  has been done yet; internal held-out metrics are not clinical validation.
- The educational summary is generated text (Groq) with a static fallback; it
  is not reviewed by a clinician per request.
- Rate limiting and the prediction queue are in-process; they do not span
  multiple instances.

## Repository layout

```
backend/    FastAPI API, ONNX inference, tests, checkpoints/v3 (Git LFS)
frontend/   React + Vite UI (scan, result, history, clinic finder)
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
