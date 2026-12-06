"""ONNX Runtime inference engine with dynamic HuggingFace Hub streaming."""

import os
import hashlib
from typing import Optional, Tuple
import numpy as np
from PIL import Image

try:
    import onnxruntime as ort
except ImportError:
    ort = None

try:
    from huggingface_hub import hf_hub_download
except ImportError:
    hf_hub_download = None

IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def preprocess_image(image: Image.Image, target_size: Tuple[int, int] = (380, 380)) -> np.ndarray:
    """Preprocess PIL RGB image into standardized (1, 3, H, W) NCHW float32 tensor."""
    rgb_image = image.convert("RGB").resize(target_size, Image.Resampling.BILINEAR)
    np_img = np.array(rgb_image, dtype=np.float32) / 255.0
    norm_img = (np_img - IMAGENET_MEAN) / IMAGENET_STD
    chw_img = np.transpose(norm_img, (2, 0, 1))
    return np.expand_dims(chw_img, axis=0).astype(np.float32)


def _load_head(model_path: Optional[str]):
    """Load the retrained linear head (HAM10000 + PAD-UFES-20) if present next to the model."""
    import json
    if not model_path:
        return None
    head_path = os.path.join(os.path.dirname(model_path), "head_v2.json")
    if os.getenv("DISABLE_HEAD_V2") or not os.path.exists(head_path):
        return None
    with open(head_path) as f:
        h = json.load(f)
    import base64
    W = np.frombuffer(base64.b64decode(h["weight_f32_b64"]), dtype="<f4").reshape(h["shape"]).astype(np.float32)
    return W, np.asarray(h["bias"], dtype=np.float32)


def _load_head_temperature(model_path: Optional[str]) -> Optional[float]:
    """Read the post-head calibration temperature persisted by retraining."""
    import json
    if not model_path or os.getenv("DISABLE_HEAD_V2"):
        return None
    head_path = os.path.join(os.path.dirname(model_path), "head_v2.json")
    if not os.path.exists(head_path):
        return None
    try:
        with open(head_path) as f:
            value = json.load(f).get("temperature")
        return float(value) if value is not None and float(value) > 0 else None
    except (OSError, TypeError, ValueError):
        return None


class ONNXInferenceEngine:
    """Ultra-fast CPU inference runner using ONNX Runtime with sub-250ms target."""

    def __init__(self, model_path: Optional[str] = None, hf_repo_id: Optional[str] = None):
        self.session = None
        self.input_name = "input"
        self.output_name = "output"
        self.model_path = model_path
        self.calibration_temperature: Optional[float] = None
        self.head_version = "base-head"
        self.head = None  # set by _initialize_session when retrained head is present
        self._initialize_session(model_path, hf_repo_id)

    def _initialize_session(self, model_path: Optional[str], hf_repo_id: Optional[str]) -> None:
        """Initialize ONNX session from local file, alt path, or HuggingFace Hub."""
        # 1. Try caller-supplied path
        resolved_path: Optional[str] = model_path if model_path and os.path.exists(model_path) else None

        # 2. Try sibling checkpoints/ path relative to this file
        if resolved_path is None:
            alt_path = os.path.join(os.path.dirname(__file__), "..", "..", "checkpoints", "efficientnet_b4_ham10000.onnx")
            alt_path = os.path.normpath(alt_path)
            if os.path.exists(alt_path):
                resolved_path = alt_path

        # 3. Fall back to default relative path (works when CWD is backend/)
        if resolved_path is None:
            default_path = "checkpoints/efficientnet_b4_ham10000.onnx"
            if os.path.exists(default_path):
                resolved_path = default_path

        # 4. Stream from HuggingFace Hub as last resort
        if resolved_path is None and hf_repo_id and hf_hub_download is not None:
            try:
                resolved_path = hf_hub_download(
                    repo_id=hf_repo_id,
                    filename="efficientnet_b4_ham10000.onnx"
                )
            except Exception:
                resolved_path = None

        if resolved_path and os.path.exists(resolved_path) and ort is not None:
            self.model_path = resolved_path
            sess_options = ort.SessionOptions()
            sess_options.intra_op_num_threads = 2
            sess_options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            # Return memory to the OS after each run instead of keeping a growing arena (fits Render's 512 MB)
            sess_options.enable_cpu_mem_arena = False
            self.session = ort.InferenceSession(
                resolved_path,
                sess_options=sess_options,
                providers=["CPUExecutionProvider"]
            )
            self.input_name = self.session.get_inputs()[0].name
            self.output_name = self.session.get_outputs()[0].name
            outputs = [o.name for o in self.session.get_outputs()]
            self.head = _load_head(resolved_path) if "features" in outputs else None
            self.calibration_temperature = _load_head_temperature(resolved_path) if self.head is not None else None
            head_path = os.path.join(os.path.dirname(resolved_path), "head_v2.json")
            if self.head is not None and os.path.exists(head_path):
                with open(head_path, "rb") as handle:
                    self.head_version = hashlib.sha256(handle.read()).hexdigest()[:16]

    def _logits(self, tensor: np.ndarray) -> np.ndarray:
        """Logits for a (1,3,H,W) tensor, using the retrained head when available."""
        if self.head is not None:
            feats = self.session.run(["features"], {self.input_name: tensor})[0]
            pooled = feats.mean(axis=(2, 3))
            W, b = self.head
            return (pooled @ W.T + b)[0]
        return self.session.run(None, {self.input_name: tensor})[0][0]

    def run_inference(self, image: Image.Image) -> Tuple[np.ndarray, np.ndarray]:
        """Execute forward pass and return (raw_logits, activation_map).

        Uses 3-view TTA (original + horizontal flip + vertical flip) for orientation-invariant
        predictions, and computes analytical Class Activation Mapping (CAM) directly from the
        convolutional feature tensor in 0 additional forward passes (sub-350ms CPU execution).

        Returns:
            Tuple containing:
                - raw_logits: Array of shape (7,)
                - activation_map: 2D class activation map of shape (12, 12)
        """
        if self.session is None:
            raise RuntimeError("Production ONNX session not loaded. Ensure checkpoints/efficientnet_b4_ham10000.onnx exists.")

        tensor = preprocess_image(image)
        # Average original and horizontally/vertically flipped views so predictions are
        # less sensitive to lesion orientation and asymmetric dermatoscopic lighting.
        flipped_tensor = np.ascontiguousarray(tensor[:, :, :, ::-1])
        vertical_tensor = np.ascontiguousarray(tensor[:, :, ::-1, :])

        if self.head is not None:
            f1 = self.session.run(["features"], {self.input_name: tensor})[0]
            f2 = self.session.run(["features"], {self.input_name: flipped_tensor})[0]
            f3 = self.session.run(["features"], {self.input_name: vertical_tensor})[0]

            W, b = self.head
            l1 = (f1.mean(axis=(2, 3)) @ W.T + b)[0]
            l2 = (f2.mean(axis=(2, 3)) @ W.T + b)[0]
            l3 = (f3.mean(axis=(2, 3)) @ W.T + b)[0]
            logits = (l1 + l2 + l3) / 3.0

            # Compute Class Activation Map (CAM) analytically from the baseline view:
            # CAM_c(y, x) = ReLU(sum_k W_{c, k} * features_{0, k, y, x})
            top_class_idx = int(np.argmax(logits))
            cam = np.maximum(0.0, np.tensordot(W[top_class_idx], f1[0], axes=(0, 0))).astype(np.float32)
            return logits, cam

        # Fallback when retrained head is not active
        logits = (self._logits(tensor) + self._logits(flipped_tensor) + self._logits(vertical_tensor)) / 3.0
        cam = np.ones((12, 12), dtype=np.float32)
        return logits, cam
