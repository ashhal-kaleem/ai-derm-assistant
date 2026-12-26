# Inference worker deployment

## Current status (2026-12-26)

Production **does** delegate to a worker, and that worker serves the full
three-member ensemble. The worker is a Hugging Face Gradio Space on the
free ZeroGPU hardware tier (2 vCPU, 16 GB RAM), which has the memory the
Vercel function and the 512 MB Railway container never had:

- Space: <https://huggingface.co/spaces/ashhal/dermassist-worker>, endpoint
  <https://ashhal-dermassist-worker.hf.space>.
- `GET /health` there: `model_mode: "full_ensemble"`,
  `active_members: [convnextv2_tiny, effnetv2_s, eva02_small]`,
  `degraded: false`. Weights 222.5 MB in the Space repo, engine load ~0.5 s.
- `POST /infer` requires a bearer token (`WORKER_TOKEN` Space secret, set as
  `INFERENCE_WORKER_TOKEN` in the Vercel project) and returns raw logits plus
  the occlusion map. Temperature scaling, the 0.34 melanoma threshold, the
  risk bands and abstention all stay in the Vercel backend, so the model
  maths are unchanged from the validated configuration.
- Inference runs on CPU (`CPUExecutionProvider`). No `@spaces.GPU` function
  is called, so no ZeroGPU quota is consumed; one is declared only because
  the platform refuses to start a Space that declares none.
- Measured 2026-12-26: `/infer` 3.3-3.9 s per prediction; a production scan
  through the API 6.2-6.7 s with the heatmap inline and the Supabase save,
  3.95 s without the heatmap; worker cold start (container restart) ready in
  about 16-21 s, so the first scan after the Space has been idle pays that
  once. A paused Space does not wake on request (it answers 503), so pausing
  it is not a maintenance mode.
- Vercel project `ai-derm-assistant-api`: `INFERENCE_WORKER_URL`,
  `INFERENCE_WORKER_TOKEN`, `INFERENCE_WORKER_TIMEOUT_SECONDS=90`. Production
  `/health` reports `model_mode: "worker"`,
  `model_version: "dermassist-v3-ensemble-worker"`, `degraded: false`.

Compact EVA02-S INT8 (accuracy 0.7706, macro F1 0.6594, melanoma recall
0.8639 at the 0.34 threshold, malignant AUC 0.9323) is the previous
production configuration (2026-12-08 to 2026-12-22, restored
2026-12-25 to 2026-12-26) and the documented fallback, not what serves
today.

The Railway path below is history. One worker ran briefly on Railway Free
(512 MB RAM, 1 vCPU) built from `backend/Dockerfile.worker`, but both
variants tried there failed the production smoke test, so the owner deleted
the `dermassist-worker` service on 2026-12-25; the Railway project
`gleaming-manifestation` remains, empty.

There is no Render deployment and no `render.yaml` in this repo. A Render
Blueprint was tried on 2026-12-25 and removed the same day: service
creation failed three times because the account's December free
instance-hours were exhausted (751.45/750). The original Render backend
was retired in November 2026 when that account was suspended and the
backend moved to Vercel.

## Why a worker was attempted

The validated full three-member ensemble takes ~88 s per prediction on
Vercel serverless CPU (measured 2026-12-25; a second warm request timed
out at 90 s). The same configuration measured ~6.4 s on 2 real CPU
cores. Delegating to a standalone container worker was the free-plan
route to serving more than the compact member.

History that matters: until 2026-12-22 production actually ran compact
EVA02-INT8-only mode (the two fp32 members were excluded from the Vercel
bundle), which is why scans were fast. Commit d936d0a bundled all three
members; full-ensemble inference then measured ~88 s on Vercel.

## What was measured on Railway Free (2026-12-25)

- **fp32 ensemble** (ConvNeXt-V2-T + EfficientNetV2-S fp32, EVA02-S
  INT8): health reported the full ensemble, but inference OOM-killed —
  idle 449-471 MB of 512 MB, peak 521 MB, HTTP 502 after ~45 s, process
  restarted.
- **Selective-INT8 variant** (`dermassist-v3-ensemble-selint8`,
  `model_mode: "full_ensemble_selective_int8"`): ConvNeXt-V2-T dynamic
  INT8 quantized at image-build time from the SHA-verified fp32 file
  (the build fails unless the output SHA-256 equals the evaluated
  artifact — never weaken that check), EfficientNetV2-S fp32, EVA02-S
  INT8; weights 222.5 MB -> 139.4 MB. EfficientNet stays fp32 because
  both dynamic and static INT8 quantization of it hurt melanoma recall
  in held-out evaluation, and static-quantized ConvNeXt collapsed (solo
  melanoma recall 0.0 at n=250). Its health check passed, but the
  production smoke still failed: `POST /infer` returned 502 after
  ~44.8 s with the process restarting at 451-452 MB idle of 512 MB —
  memory pressure, not a code error. Production was returned to compact
  the same day.

Held-out evaluation also gates any revival: on the full lesion-disjoint
test split (n=1,975) the selective variant scored macro F1 0.7127
against the 0.7524 gate (melanoma recall 0.8691, accuracy 0.8294), so it
must not be presented as equivalent to the validated ensemble
(macro F1 0.7624). A two-member EfficientNetV2-S fp32 + EVA02-S INT8
configuration measured accuracy 0.8066, macro F1 0.6891, melanoma recall
0.8639, AUC 0.9468 (~110.9 MB) and is a possible future candidate only
behind the same smoke gate and explicit owner approval.

## Packaging that remains

- `backend/src/api/worker.py` — the worker app (`POST /infer`, bearer
  auth, fail-closed in production without a token).
- `backend/Dockerfile.worker` + `backend/requirements-worker.txt` —
  minimal image; model files download from GitHub LFS media and are
  SHA-256-verified at build time.
- `backend/railway.json` — Railway service settings (root `backend`,
  healthcheck `/health`). Railway auto-deploy from GitHub was broken
  when last used; a manual "Deploy latest commit" was required, and
  "Redeploy" rebuilds the same old commit.

## Host choice (free plan only, checked 2026-12-25)

- **Railway free**: 512 MB RAM, 1 vCPU, sleeps when idle. The worker
  service there was deleted 2026-12-25 after both smoke failures;
  memory is the binding constraint (above).
- **Render free**: tried and removed (see status). Do not re-add a
  Blueprint without a working account and free hours.
- **Hugging Face Spaces**: Docker/CPU Spaces require PRO ($9/month),
  but a Gradio Space on the free ZeroGPU hardware tier (2 vCPU, 16 GB
  RAM) is free and is what production uses since 2026-12-26, running
  inference on CPU so no ZeroGPU quota is consumed. A keep-warm CI job
  (`.github/workflows/keep-warm.yml`) pings it every 10 minutes; a
  paused Space answers 503 and does not wake on request.
- **Northflank/Fly.io/Oracle/Cloud Run**: need a payment method on
  file. Not used under the free-plan/no-card rule.

## Changing or re-enabling delegation (checklist)

Only after a variant passes held-out evaluation gates and a production
smoke test:

1. Deploy the worker image; wait for its `/health` to report the exact
   expected `model_mode`, `degraded: false`, and all expected
   `active_members`.
2. Smoke the worker directly with a synthetic image
   (`save_to_cloud=false`, summary off): HTTP 200, heatmap present,
   measured latency and memory headroom recorded. Repeat warm.
3. Set `INFERENCE_WORKER_URL`, `INFERENCE_WORKER_TOKEN` (same value as
   the worker's; never paste it into chat or the repo), and
   `INFERENCE_WORKER_TIMEOUT_SECONDS` in the Vercel backend project,
   then redeploy the backend.
4. Verify backend `/health` reports `model_mode: "worker"`, run one
   production prediction, and record the measured latency. If anything
   fails, remove `INFERENCE_WORKER_URL` and redeploy — that returns
   production to compact immediately.

## Security

- The worker refuses `/infer` in production when no token is configured
  (503), and requires `Authorization: Bearer <token>` otherwise. A
  public tokenless worker would be an open inference endpoint.
- The worker receives the lesion image and metadata from the backend.
  It stores nothing; keep it that way. Photo persistence, consent, and
  retention remain backend product decisions.
- Rotate the token by changing it on both the worker host and Vercel
  and redeploying both.
