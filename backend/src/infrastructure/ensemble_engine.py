"""ONNX Runtime engine for the DermAssist v3 models (full ensemble, compact INT8, or remote worker).

Each member takes an image tensor and a 19-dim metadata vector. When all 3
members exist on disk, ensemble logits are log(mean softmax over members, each
averaged over the TTA views). On size-constrained serverless hosts (Vercel),
only the compact INT8 member (eva02_small_int8.onnx, ~30 MB) may be bundled;
alternatively, INFERENCE_WORKER_URL delegates inference to an external worker.
"""

import hashlib
import io
import json
import os
from typing import Any, Dict, List, Optional, Tuple

import httpx
import numpy as np
from PIL import Image

from src.infrastructure.v3_preprocess import base_image, meta_vector, tta_batch, to_tensor

try:
    import onnxruntime as ort
except ImportError:  # pragma: no cover
    ort = None

DEFAULT_V3_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "checkpoints", "v3"))
CONFIG_NAME = "model_v3.json"


def _softmax(z: np.ndarray) -> np.ndarray:
    z = z - z.max(axis=-1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=-1, keepdims=True)


class V3EnsembleEngine:
    """Loads available v3 ONNX members (or delegates to remote worker) for CPU inference."""

    def __init__(
        self,
        model_dir: Optional[str] = None,
        threads: int = 2,
        worker_url: Optional[str] = None,
        worker_token: Optional[str] = None,
        worker_timeout: float = 25.0,
    ):
        self.model_dir = model_dir or DEFAULT_V3_DIR
        self.worker_url = worker_url.rstrip("/") if worker_url else None
        self.worker_token = worker_token
        self.worker_timeout = worker_timeout
        self.sessions: Dict[str, Any] = {}
        self.active_members: List[Dict[str, Any]] = []
        self.session = None  # health-check compatibility: truthy when inference is ready
        self.config: Dict[str, Any] = {}
        self.calibration_temperature: Optional[float] = None
        self.mel_threshold: Optional[float] = None
        self.model_version = "unknown"
        self.head_version = "unknown"
        self._load(threads)

    def _load(self, threads: int) -> None:
        cfg_path = os.path.join(self.model_dir, CONFIG_NAME)
        if os.path.exists(cfg_path):
            with open(cfg_path, "rb") as fh:
                raw = fh.read()
            self.config = json.loads(raw)
            self.head_version = hashlib.sha256(raw).hexdigest()[:16]
            self.calibration_temperature = float(self.config["temperature"])
            self.mel_threshold = self.config.get("mel_threshold")
        else:
            self.calibration_temperature = 1.0

        if self.worker_url:
            base_ver = self.config.get("model_version", "dermassist-v3-ensemble")
            self.model_version = f"{base_ver}-worker"
            self.session = {"worker": self.worker_url}
            return

        if not self.config or ort is None:
            return

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        opts.enable_cpu_mem_arena = False
        opts.enable_mem_pattern = False  # lower peak RAM

        loaded_members: List[Dict[str, Any]] = []
        for member in self.config["members"]:
            path = os.path.join(self.model_dir, member["file"])
            if not os.path.exists(path) or os.path.getsize(path) < 1_000_000:
                continue
            self.sessions[member["name"]] = ort.InferenceSession(
                path, sess_options=opts, providers=["CPUExecutionProvider"]
            )
            loaded_members.append(member)

        if not loaded_members:
            self.sessions = {}
            self.active_members = []
            self.session = None
            return

        self.active_members = loaded_members
        base_ver = self.config.get("model_version", "dermassist-v3-ensemble")
        if len(loaded_members) == len(self.config["members"]):
            self.model_version = base_ver
        else:
            names = "+".join(m["name"] for m in loaded_members)
            self.model_version = f"{base_ver}-compact-{names}"
            # Ensemble temperature (T=0.5973 < 1.0) sharpens averaged ensemble logits;
            # do not sharpen solo compact-mode logits beyond T=1.0 without solo calibration.
            if self.calibration_temperature is not None:
                self.calibration_temperature = max(1.0, self.calibration_temperature)
        self.session = self.sessions

    @property
    def loaded(self) -> bool:
        return bool(self.worker_url) or bool(self.sessions)

    @property
    def expected_member_names(self) -> List[str]:
        return [m["name"] for m in self.config.get("members", [])]

    @property
    def active_member_names(self) -> List[str]:
        return [m["name"] for m in self.active_members]

    @property
    def mode(self) -> str:
        if self.worker_url:
            return "worker"
        if not self.sessions:
            return "unavailable"
        if len(self.active_members) == len(self.expected_member_names):
            # A serving variant (e.g. selective INT8 quantization of one
            # member) is all three members but not the identical validated
            # fp32 configuration, so health must not claim plain
            # "full_ensemble" for it.
            variant = self.config.get("serving_variant")
            return f"full_ensemble_{variant}" if variant else "full_ensemble"
        return "compact"

    @property
    def degraded(self) -> bool:
        # A worker's members cannot be inspected from here; its own health
        # endpoint is responsible for reporting them. Locally, anything
        # short of the full validated ensemble is degraded.
        return self.mode in ("compact", "unavailable")

    def _member_logits(
        self, name: str, image_batch: np.ndarray, meta: np.ndarray, max_batch: int = 5
    ) -> np.ndarray:
        """Run one member over a batch of views/patches.

        The ONNX export has a dynamic batch axis, so the 4 TTA views go in
        one run and the occlusion patches in chunks of ``max_batch`` (chunked
        to bound peak activation memory on serverless). This changes only
        execution batching: same members, views, preprocessing, temperature
        and threshold, so the validated metrics configuration is unchanged.
        Previously every view/patch was its own run — 22 sequential ONNX
        runs per prediction — which timed out on Vercel (measured
        2026-12-25: /predict no response within 90-120 s while /health
        reported the full ensemble loaded).
        """
        session = self.sessions[name]
        out = []
        for start in range(0, image_batch.shape[0], max_batch):
            chunk = np.ascontiguousarray(image_batch[start:start + max_batch])
            chunk_meta = (
                np.repeat(meta, chunk.shape[0], axis=0) if meta.shape[0] == 1 else meta[start:start + max_batch]
            )
            out.append(session.run(None, {"image": chunk, "meta": np.ascontiguousarray(chunk_meta)})[0])
        return np.concatenate(out, axis=0)

    def _remote_infer(self, image: Image.Image, metadata: Optional[Dict[str, Any]]) -> Tuple[np.ndarray, np.ndarray]:
        buf = io.BytesIO()
        image.convert("RGB").save(buf, format="JPEG", quality=92)
        headers: Dict[str, str] = {}
        if self.worker_token:
            headers["Authorization"] = f"Bearer {self.worker_token}"
        files = {"file": ("lesion.jpg", buf.getvalue(), "image/jpeg")}
        data = {"metadata_json": json.dumps(metadata or {})}
        resp = httpx.post(
            f"{self.worker_url}/infer",
            files=files,
            data=data,
            headers=headers,
            timeout=self.worker_timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        logits = np.asarray(payload["logits"], dtype=np.float32)
        saliency = np.asarray(payload.get("saliency") or np.zeros((4, 4)), dtype=np.float32)
        return logits, saliency

    def ensemble_logits(self, image: Image.Image, metadata: Optional[Dict[str, Any]] = None) -> np.ndarray:
        if self.worker_url:
            logits, _ = self._remote_infer(image, metadata)
            return logits
        if not self.sessions:
            raise RuntimeError("v3 model(s) not loaded. Ensure checkpoints/v3/ holds model_v3.json and .onnx files.")
        pp = self.config["preprocess"]
        base = base_image(image, pp.get("pre_resize", 448), pp.get("sog_power", 6))
        meta = meta_vector(metadata, self.config["meta_schema"])
        views = self.config.get("tta", ["identity"])
        probs = []
        for member in self.active_members:
            batch = tta_batch(to_tensor(base, member["input_size"]), views)
            logits = self._member_logits(member["name"], batch, meta).mean(axis=0)
            probs.append(_softmax(logits))
        return np.log(np.clip(np.mean(probs, axis=0), 1e-8, 1.0)).astype(np.float32)

    def occlusion_map(self, image: Image.Image, metadata: Optional[Dict[str, Any]], target_idx: int) -> np.ndarray:
        """Occlusion sensitivity on one loaded member, single view: confidence drop per hidden patch."""
        if self.worker_url:
            _, saliency = self._remote_infer(image, metadata)
            return saliency
        occ = self.config.get("occlusion", {})
        # Explainability only — the prediction logits above come from the
        # full ensemble either way. Prefer the INT8 member for the occlusion
        # passes: it is the cheapest member to run grid*grid+1 times, and
        # the fp32 member made the heatmap roughly half the prediction cost.
        preferred = "eva02_small" if "eva02_small" in self.sessions else occ.get("member")
        name = preferred if preferred in self.sessions else next(iter(self.sessions))
        grid = int(occ.get("grid", 4))
        member = next(m for m in self.active_members if m["name"] == name)
        pp = self.config["preprocess"]
        tensor = to_tensor(base_image(image, pp.get("pre_resize", 448), pp.get("sog_power", 6)), member["input_size"])
        meta = meta_vector(metadata, self.config["meta_schema"])
        size = tensor.shape[2]
        ph = size // grid
        batch = [tensor[0]]
        for r in range(grid):
            for c in range(grid):
                t = tensor[0].copy()
                t[:, r * ph:(r + 1) * ph, c * ph:(c + 1) * ph] = 0.0
                batch.append(t)
        probs = _softmax(self._member_logits(name, np.ascontiguousarray(np.stack(batch)), meta))
        base_p = probs[0, target_idx]
        return (base_p - probs[1:, target_idx]).reshape(grid, grid).astype(np.float32)

    def run_inference(self, image: Image.Image, metadata: Optional[Dict[str, Any]] = None) -> Tuple[np.ndarray, np.ndarray]:
        """Return (logits (7,), occlusion map (grid, grid))."""
        if self.worker_url:
            return self._remote_infer(image, metadata)
        logits = self.ensemble_logits(image, metadata)
        saliency = self.occlusion_map(image, metadata, int(np.argmax(logits)))
        return logits, saliency
