# Model Card — DermAssist AI v3 ensemble

## Model details

- **Model:** `dermassist-v3-ensemble`, a three-member ONNX ensemble.
  Each member takes the image plus 19 metadata features (age, sex,
  anatomical site).
  - ConvNeXt-V2-Tiny, 384×384, fp32
  - EfficientNetV2-S, 384×384, fp32
  - EVA02-Small, 336×336, dynamic INT8
- **Classes (7):** `akiec`, `bcc`, `bkl`, `df`, `mel`, `nv`, `vasc`
- **Inference:** shades-of-gray colour constancy, 4-view test-time
  augmentation (identity, hflip, vflip, transpose), mean-softmax ensemble,
  temperature scaling T = 0.5973, melanoma decision threshold 0.34 chosen
  on the calibration split. Uncertain results abstain instead of being
  presented as benign.
- **Exact configuration:** [`backend/checkpoints/v3/model_v3.json`](backend/checkpoints/v3/model_v3.json).
  `GET /health` on a deployment reports `model_version`, `model_mode`,
  `active_members`, `expected_members`, and `degraded`. The metrics below
  apply when `model_mode` is `full_ensemble`, and when it is `worker` — the
  same three members, served by the external inference worker instead of
  in-process. **Production serves the full ensemble through that worker
  since 2026-12-26** (`/health` reports `model_mode: "worker"`,
  `model_version: "dermassist-v3-ensemble-worker"`, `degraded: false`).
  Serving variants report their own mode and carry their own measured
  metrics below: `full_ensemble_selective_int8` (ConvNeXt dynamic INT8 +
  EffNet fp32 + EVA02 INT8; tried on 2026-12-25, its production smoke test
  failed — idle memory 452 MB of a 512 MB limit, process killed during
  inference — so it never served) and `compact` (EVA02 INT8 only,
  `degraded: true`, the single-model configuration that served production
  from 2026-12-08 to 2026-12-22 and again 2026-12-25 to 2026-12-26, and
  is the documented fallback). Neither
  variant may be presented with the full-ensemble metrics.

## Intended use

DermAssist AI is being developed toward a free, non-commercial product for
real users, and the code is open source (Apache-2.0; weights CC BY-NC 4.0 —
see [NOTICE](NOTICE)).

**Current intended use is educational / preliminary screening information
only.** The model is not a medical device, is not approved by the FDA, CE,
or any other regulator, and must not be used to diagnose, triage, or
reassure anyone about a skin lesion. Any suspicious, changing, bleeding, or
persistent lesion must be examined in person by a dermatologist.

Real-user triage claims are gated on work that has not happened yet:
external validation on phone photos and across skin tones, prospective
evaluation against dermatologist labels, privacy/consent/retention
controls, and a regulatory pathway for the target market. Until those
gates pass, deployments must keep the educational framing and the
permanent medical disclaimer.

Out of scope: definitive diagnosis, ruling out melanoma, screening
asymptomatic populations, use on non-lesion images, and any commercial use
of the weights.

## Training data

HAM10000: 10,015 dermatoscopic images of pigmented skin lesions from
clinics in Austria and Australia, distributed under CC BY-NC 4.0
(attribution in [NOTICE](NOTICE)). Training used a lesion-disjoint
train/val/cal/test split (seed 2026), so no lesion appears in more than
one split. The dataset is not redistributed in this repository.

Known dataset biases: dermatoscopic (not phone) images, predominantly
lighter skin tones, clinic-acquired framing and lighting. Performance on
ordinary phone photos and on skin tones under-represented in HAM10000 is
**not validated**.

## Measured performance (full ensemble, backend configuration)

Held-out test split, 1,975 images, EVA02 INT8 + 4-view TTA + temperature +
0.34 melanoma threshold:

| Metric | Value |
|---|---|
| Accuracy | 0.8359 |
| Balanced accuracy | 0.7536 |
| Macro F1 | 0.7624 |
| Melanoma recall (at 0.34 threshold) | 0.8534 |
| Malignant AUC | 0.950 |

Without the melanoma threshold (plain argmax): accuracy 0.8557, macro F1
0.7722, ECE 0.0289, with lower melanoma recall. The threshold trades
overall accuracy for catching more melanomas.

## Measured performance (serving variants, same test split)

Free hosting cannot hold the fp32 ensemble: Vercel serverless measured
~88 s/prediction and the Railway Free worker (512 MB RAM) OOM-killed at
521 MB peak (2026-12-25). INT8 candidates were evaluated on the exact
held-out split (n=1,975, same TTA/temperature/threshold). Both failed a
pre-set gate of at most 0.01 drop in accuracy, macro F1, and melanoma
recall versus the fp32 configuration — macro F1 fell ~0.05 in each,
driven by rare-class recall (df 0.27, akiec ~0.50). The selective variant was deployed on 2026-12-25 because it beats
compact mode on every metric, but its production smoke test failed:
idle memory 452 MB on the 512 MB worker, sampled 486 MB during
inference, process killed and restarted mid-request (no response in
110 s). Production therefore fell back to compact EVA02-only on
2026-12-25, and since 2026-12-26 serves the exact full ensemble through
a Hugging Face Space inference worker (`model_mode: "worker"`,
`degraded: false`; measured scan 6.2-6.7 s warm with the heatmap
inline). The selective
variant remains labelled `dermassist-v3-ensemble-selint8` /
`full_ensemble_selective_int8` so it never claims the metrics above;
serving it needs a host with more memory or lazy per-member loading.

| Variant | Weights | Accuracy | Macro F1 | Mel recall | Malignant AUC | ECE |
|---|---|---|---|---|---|---|
| Selective INT8 (ConvNeXt INT8 + EffNet fp32 + EVA02 INT8) | 139.4 MB | 0.8294 | 0.7127 | 0.8691 | 0.9489 | 0.0341 |
| Compact (EVA02 INT8 only; production 2026-12-08 to 2026-12-22 and 2026-12-25 to 2026-12-26) | 30.2 MB | 0.7706 | 0.6594 | 0.8639 | 0.9323 | 0.0958 |
| All-INT8 best (ConvNeXt dyn + EffNet static + EVA02; not deployed) | 81.6 MB | 0.8370 | 0.7135 | 0.8429 | 0.9467 | 0.0343 |

Rejected during evaluation: static-quantized ConvNeXt (solo melanoma
recall 0.0 at n=250), EffNet INT8 in either form (melanoma recall loss),
cross-image batching (changed probabilities). The exact full-ensemble
configuration was restored on free hosting on 2026-12-26 via the
Hugging Face Space worker, so the full-ensemble metrics at the top of
this card are the production truth while `/health` reports
`model_mode: "worker"` with `degraded: false`; the variant numbers
above apply only to their own configurations.

These are internal held-out numbers on dermatoscopic images from the same
dataset distribution. They are not clinical validation, not phone-photo
performance, and not subgroup performance. No external, prospective, or
skin-tone-stratified evaluation has been done yet.

## Limitations and risks

- Phone photos differ from dermatoscopic training images in lighting,
  distance, focus, and colour; accuracy there is unknown.
- Skin tones under-represented in HAM10000 may see worse performance;
  this has not been measured.
- A benign-looking output must never delay care for a changing lesion;
  the UI keeps a permanent disclaimer and abstains on uncertain images.
- The plain-language summary is generated text (Groq) with a static
  fallback; it is not reviewed by a clinician per request.
- Rate limiting and the prediction queue are currently in-process and do
  not span multiple serverless instances.
- Photo persistence, consent, retention, and deletion controls are part of
  the product-safety roadmap and must be in place before any real-user
  launch beyond an educational beta.

## License

- Code: Apache License 2.0 ([LICENSE](LICENSE)).
- Weights in `backend/checkpoints/`: CC BY-NC 4.0, non-commercial only,
  with HAM10000 attribution ([NOTICE](NOTICE)).
- Clinic/map data: OpenStreetMap contributors, ODbL 1.0.

Commercial use of the weights requires permission from the dataset rights
holders or retraining on commercially licensed data. The code license
does not relax the weights restriction.
