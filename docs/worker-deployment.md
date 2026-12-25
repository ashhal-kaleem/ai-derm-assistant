# Inference worker deployment

## Why a worker

The validated full three-member ensemble takes ~88 s per prediction on
Vercel serverless CPU (measured 2026-12-25; a second warm request timed out
at 90 s, and the frontend aborts scans at 45 s). The same configuration
measured ~6.4 s on 2 real CPU cores. So the Vercel backend delegates
inference to a standalone worker running the identical model
configuration: same members, TTA views, preprocessing, temperature, and
melanoma threshold. `/health` on the backend then reports
`model_mode: "worker"`; the worker's own `/health` reports the exact
members it loaded and `degraded` if any member is missing.

The worker app already existed (`backend/src/api/worker.py`); this change
packages it: `backend/Dockerfile.worker` (minimal deps in
`backend/requirements-worker.txt`, model files downloaded from GitHub LFS
media and SHA-256-verified at build time) and a Render Blueprint
(`render.yaml`).

## Host choice (free plan only)

Checked 2026-12-25:

- **Hugging Face Spaces** Docker/CPU now requires PRO ($9/month). Not free.
- **Render free**: 512 MB RAM, shared CPU, no card for the free web
  service, spins down after 15 min idle, ~1 min wake. Blueprint in repo.
- **Railway free**: $5/month credit, ~0.5 GB RAM / 1 vCPU, sleeps when
  idle. Same Dockerfile works.
- **Northflank/Fly.io/Oracle/Cloud Run**: always-on or bigger, but need a
  payment method on file. Not used under the free-plan/no-card rule.

Render free is the default route. Its limits are real: 512 MB must hold
213 MB of weights plus activations, and the first scan after idle pays
the wake-up. If the worker OOMs or wake latency is unacceptable, the
fallback order is Railway (same Dockerfile), then re-evaluating compact
mode with its own validated metrics. Do not silently serve compact mode
under full-ensemble metrics.

## Deploy (Render)

1. Render dashboard -> New -> Blueprint -> connect
   `ashhal-kaleem/ai-derm-assistant`. Render reads `render.yaml` and
   creates the `dermassist-worker` free web service.
2. Wait for the build (it downloads and verifies the three `.onnx` files)
   and for `/health` to report `model_mode: "full_ensemble"`,
   `degraded: false`, all three `active_members`.
3. In the Render service's Environment tab, copy the generated
   `INFERENCE_WORKER_TOKEN` value. Do not paste it into chat or the repo.
4. In the Vercel `ai-derm-assistant-api` project, set:
   - `INFERENCE_WORKER_URL` = the Render service URL
     (e.g. `https://dermassist-worker.onrender.com`)
   - `INFERENCE_WORKER_TOKEN` = the same token as Render
   - `INFERENCE_WORKER_TIMEOUT_SECONDS` = `90` (covers wake-up + inference;
     the frontend scan timeout must stay above this)
5. Redeploy the Vercel backend, then verify:
   - Backend `GET /health`: `model_mode: "worker"`, `degraded: false`.
   - Worker `GET /health`: `model_mode: "full_ensemble"`, 3 active members.
   - One production prediction with `save_to_cloud=false`: HTTP 200,
     `model_version: "dermassist-v3-ensemble-worker"`, heatmap present,
     and the measured latency recorded. Repeat warm; the warm number is
     the one real users should see.

## Security

- The worker refuses `/infer` in production when no token is configured
  (503), and requires `Authorization: Bearer <token>` otherwise. A public
  tokenless worker would be an open inference endpoint.
- The worker receives the lesion image and metadata from the backend. It
  stores nothing; keep it that way. Photo persistence/consent/retention
  remains a backend product decision.
- Rotate the token by changing it in both Render and Vercel and
  redeploying both.
