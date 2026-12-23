# DermAssist AI

[![CI Checks](https://github.com/ashhal-kaleem/ai-derm-assistant/actions/workflows/backend-tests.yml/badge.svg)](https://github.com/ashhal-kaleem/ai-derm-assistant/actions/workflows/backend-tests.yml)

Educational skin-lesion triage assistant trained on the HAM10000 benchmark.
Upload a lesion image (with optional age, sex, and anatomical site) and get a
calibrated 7-class prediction, a risk tier, an occlusion-sensitivity heatmap, a
plain-language educational summary, a PDF report, longitudinal lesion history,
and a nearby-clinic finder.

> **Medical notice:** DermAssist AI is an educational and preliminary
> screening tool only. It is not a medical device, is not approved by the FDA
> or CE for clinical diagnosis, and does not replace an in-person examination
> by a certified dermatologist. Any suspicious or changing lesion must be
> examined in person.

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

> **Compact mode warning:** the Vercel deployment bundles only the EVA02-S
> INT8 member (`backend/vercel.json` excludes the two fp32 members to fit the
> serverless bundle), so unless `INFERENCE_WORKER_URL` points at a worker
> hosting the full ensemble, production runs a single model. The metrics above
> are for the full ensemble; validated compact-only metrics are not yet
> measured. The API reports the active mode in `model_version`
> (e.g. `dermassist-v3-ensemble-compact-eva02_small`).

Measured latency for the full ensemble with heatmap was ~6.4 s per prediction
on 2 CPU cores (peak RAM 439 MB). Compact-mode latency on Vercel has not been
measured yet.

## Architecture

```
React + Vite frontend (Vercel)
        │  HTTPS / JSON + multipart upload
        ▼
FastAPI backend (Vercel serverless, Python 3.12)
  ├─ ONNX Runtime inference (v3 ensemble / compact INT8 / remote worker)
  ├─ Groq educational summary (static knowledge-card fallback)
  ├─ Supabase Auth + Postgres + Storage (scan history)
  ├─ Clinic search: Geoapify + OpenStreetMap Overpass, plus a bundled India snapshot (cached)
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
| `GET /health` | Status, whether the ONNX model loaded, Groq/Supabase configured flags |
| `POST /predict` | Image + optional age/sex/site → calibrated probabilities, risk tier, heatmap, summary |
| `POST /clinical-summary` | Plain-language educational summary for a result |
| `POST /report` | PDF report for a result |
| `GET/POST /history`, `GET /history/lesions`, `GET /history/{lesion_id}` | Longitudinal lesion history (Supabase Auth) |
| `GET /clinics` | Nearby dermatology clinics: OpenStreetMap Overpass first inside India, Geoapify first elsewhere, a bundled India snapshot as the last resort |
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
truth for that deployment: it reports whether the ONNX ensemble loaded, and
whether Groq and Supabase are configured. Read it there rather than trusting a
status written here, which goes stale as soon as an environment changes.

The deployed hostnames are not listed in this repository on purpose; take them
from the Vercel project.

## Clinic data

`/clinics` answers from two live sources and one bundled snapshot. Inside India
the live OpenStreetMap tier goes first, because that is where the Indian
dermatology data lives; outside India Geoapify goes first, because its coverage
is better there.

| | |
|---|---|
| Source | [Geoapify Places](https://apidocs.geoapify.com/docs/places/), GET `/v2/places`, categories `healthcare.clinic_or_praxis.dermatology` then `healthcare.clinic_or_praxis,healthcare.hospital`, `filter=circle:lon,lat,radiusMetres`, `bias=proximity:lon,lat` |
| Key | `GEOAPIFY_API_KEY`, production only. Free plan: 3,000 credits a day, one credit per 20 places returned |
| Licence | Data is OSM-derived: © OpenStreetMap contributors, ODbL 1.0, printed with every result |
| Attribution | The page prints the OSM attribution and a follow link to Geoapify, which its free plan requires |
| Live tier | OpenStreetMap Overpass, asked first inside India and merged in outside it whenever the Geoapify list is short, with the busy/broken distinction in `backend/src/services/geolocation_service.py` |
| Bundled snapshot | `backend/data/india_health_facilities.json.gz`, a dated India extract that tops up a thin live answer inside India and answers when both live sources fail; `data_snapshot` carries its date |

Neither live source is treated as final on its own. A Geoapify answer shorter
than 12 places is merged with the Overpass tier instead of standing alone, and an
empty Geoapify answer only becomes "nothing here" after the other source agrees
with it; when that second source cannot answer, the response says the list is
unconfirmed and carries the reason. The snapshot speaks last, and only inside its
coverage.

Both tiers share one 30-second budget for the whole request (Geoapify 16 s, the
live tier 14 s), so a slow source cannot spend the serverless function's limit by
itself; a pass that times out after another pass answered does not discard what
was found. Inside India the snapshot tops a thin live list up to 12 rows.

A place is badged a dermatologist only when Geoapify's own category says
dermatology. The fill tier, for slots the dermatologists leave, keeps only names
that say plastic or cosmetic surgery, general practice, family practice or
primary care, and drops eye, dental, homeopathy, Ayurveda, nursing home,
endoscopy, laboratory, pharmacy and diagnostic names: an eye hospital is not a
skin doctor, and a short honest list beats a long wrong one.

One radius per request: the page asks for the widest the API allows (50 km), there
is no widening ladder, and the response carries the radius the results came from
(`radius_km`). There is no radius control: every card shows its own distance, and
the only thing the visitor chooses is the place, their own or a town typed into
the field. A refused location or an empty result still leaves the map and the
place field usable.

## Limitations

- Trained on HAM10000 dermatoscopic images; performance on ordinary phone
  photos, and across skin tones under-represented in HAM10000, is not
  validated.
- Compact (single-model) production mode has no validated metrics yet — see
  the warning above.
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

No license has been granted yet; all rights are reserved by the author.
HAM10000 is the dataset of Tschandl, Rosendahl & Kittler (2018) and remains
under its own terms.
