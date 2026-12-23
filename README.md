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
  ├─ OpenStreetMap Overpass clinic search (cached)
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
| `GET /clinics` | Nearby dermatology clinics: bundled OSM snapshot first, live Overpass only outside its coverage |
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

`/clinics` answers from a bundled snapshot of OpenStreetMap health facilities,
searched in-process, so a demo never depends on a public API staying up.

| | |
|---|---|
| Source | [Humanitarian OpenStreetMap Team export on HDX](https://data.humdata.org/dataset/hotosm_ind_health_facilities), dataset `hotosm_ind_health_facilities` |
| Licence | Open Database License (ODbL 1.0), © OpenStreetMap contributors |
| Snapshot | 2026-10-09 (export generated 2026-10-11) |
| Records in the export | 139,664 health facilities |
| Bundled after filtering | 1,123 dermatology-tier, 1,337 fill-tier (0.24 MB JSON, 0.07 MB gzipped) |
| File | `backend/data/india_health_facilities.json.gz`, loaded lazily on first request |

The dermatology tier is `healthcare=dermatology`, then
`healthcare:speciality` containing `dermatolog`, then names matching
derma/skin/laser/cosmetic/aesthetic on clinics, doctors and hospitals. Names
that only say "laser" are often eye centres, so they rank behind the rest, and
a name that says laser or skin together with vision, eye, ophthalm or LASIK is
dropped: it is an eye centre, and badging it "Dermatologist" would be wrong.

The fill tier only holds providers who plausibly treat skin: plastic and
cosmetic surgery, general practice, family clinics and primary care. Eye
hospitals, dental clinics, homeopathy, Ayurveda, nursing homes and hospitals
whose only claim is being a hospital are excluded, because an eye hospital
ranked above a real skin clinic is worse than a shorter list.

Coordinates are tested against the country outline the export was clipped to
(geoBoundaries gbOpen IND ADM0, simplified), not a bounding box, so Lahore,
Kathmandu and Dhaka fall through to the live tiers rather than getting an empty
answer.

The lookup is three tiers, and the response says which one answered (`source`):

| Tier | Source | When |
|---|---|---|
| 1 | `bundled` | Any coordinate inside the snapshot's coverage, when it has results. In-process, no network, no key. |
| 2 | `geoapify` | Outside the snapshot's coverage whenever `GEOAPIFY_API_KEY` is set; and inside it only when the snapshot has nothing. [Geoapify Places](https://apidocs.geoapify.com/docs/places/) (free plan: 3,000 credits a day, one credit per 20 places). |
| 3 | `overpass` | Outside the snapshot's coverage, when Geoapify is unset or failing. Best effort, with the busy/broken distinction and timeouts in `backend/src/services/geolocation_service.py`. |

The order is deliberate: Geoapify is much better than the snapshot outside
India, and worse inside it, because Indian clinics carry dermatology tags in OSM
that Geoapify's categorisation does not reproduce, so its Indian answers are
hospitals rather than skin doctors. A Geoapify result is badged a dermatologist
only when Geoapify's own category says dermatology.

Searches start at 25 km, because 10 km mostly returns nothing in India and every
card already shows its own distance. An empty answer is widened to 50 km before
it is reported, and the response carries the radius the results came from
(`radius_km`). There is no radius control: the only thing the visitor chooses is
the place, their own or a town typed into the field. Only when all three are empty does the page say there are no
skin doctors in the dataset for that area, and it keeps the widen control and
the place search in view.

A Geoapify failure falls through to Overpass; it never fails the request. With
the key unset, tier 2 is inert and the service behaves exactly as tiers 1 + 3.
Geoapify's free plan requires a follow link to Geoapify next to the data it
served, so the page prints it for that tier, along with the OSM attribution.

The data is a snapshot, not a live feed. The response carries the snapshot date
and the attribution, and the page prints them under the results, which the ODbL
requires.

To rebuild after a refresh:

```bash
cd backend
python3 scripts/build_clinic_dataset.py health_facilities.geojson geoBoundaries-IND-ADM0_simplified.geojson
```

Update `SNAPSHOT` in that script and this table when you do.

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
