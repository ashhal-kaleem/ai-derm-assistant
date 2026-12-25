# Inference worker deployment

## Why a worker

The validated full three-member ensemble takes ~88 s per prediction on
Vercel serverless CPU (measured 2026-12-25; a second warm request timed out
at 90 s). The same configuration measured ~6.4 s on 2 real CPU cores. So
the Vercel backend delegates inference to a standalone worker. `/health`
on the backend then reports `model_mode: "worker"`; the worker's own
`/health` reports the exact members it loaded, its serving variant, and
`degraded` if any member is missing.

History that matters: until 2026-12-22 production actually ran compact
EVA02-INT8-only mode (the two fp32 members were excluded from the Vercel
bundle), which is why scans were fast. Commit d936d0a bundled all three
members; full-ensemble inference then measured ~88 s on Vercel and
OOM-killed on the Railway Free worker (512 MB RAM: idle 449-471 MB, peak
521 MB, 502 after 45 s, second request past Vercel's 60 s function cap,
all measured 2026-12-25).

The worker therefore serves a selective-INT8 variant: ConvNeXt-V2-T
dynamic INT8 (quantized at image-build time from the SHA-verified fp32
file; the build fails unless the output SHA-256 equals the evaluated
artifact), EfficientNetV2-S fp32, EVA02-S INT8. Weights 222.5 MB ->
139.4 MB. EffNet stays fp32 because both dynamic and static INT8
quantization of EffNet hurt melanoma recall in held-out evaluation, and
static-quantized ConvNeXt collapsed (solo melanoma recall 0.0 at n=250);
ConvNeXt dynamic INT8 was the strong member. Same TTA views,
preprocessing, temperature, and melanoma threshold. Worker `/health`
reports `model_mode: "full_ensemble_selective_int8"` and
`model_version: "dermassist-v3-ensemble-selint8"` so this variant never
claims the identical validated fp32 configuration or its metrics; its
own held-out metrics are recorded in the model card / changelog when the
full-split evaluation completes. The compact EVA02-only configuration
remains the fallback (full-split solo: accuracy 0.7706, macro F1 0.6594,
melanoma recall 0.8639 at the 0.34 threshold, malignant AUC 0.9323).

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

Render's December free instance-hours were exhausted when this was
tried (751.45/750), so the worker runs on Railway Free (512 MB RAM,
1 vCPU, sleeps when idle; first scan after idle pays wake-up plus model
load). The fp32 ensemble OOM-killed there (see above); the selective
variant's 139.4 MB of weights is sized for that limit, and production
smoke-test latency/memory must be recorded after each deploy. Do not
silently serve compact or selective mode under full-ensemble metrics.

## Deploy (Render)

1. Render dashboard -> New -> Blueprint -> connect
   `ashhal-kaleem/ai-derm-assistant`. Render reads `render.yaml` and
   creates the `dermassist-worker` free web service.
2. Wait for the build (it downloads and verifies the three `.onnx` files)
   and for `/health` to report `model_mode: "full_ensemble_selective_int8"`,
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
   - Worker `GET /health`: `model_mode: "full_ensemble_selective_int8"`, 3 active members.
   - One production prediction with `save_to_cloud=false`: HTTP 200,
     `model_version: "dermassist-v3-ensemble-selint8-worker"`, heatmap present,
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
