"""Automated integration test suite for InferenceService."""

import numpy as np
from PIL import Image

from src.domain.models import CLASS_NAMES, RiskLevel
from src.services.inference_service import InferenceService


class _FixedEngine:
    def __init__(self, probabilities):
        self.logits = np.log(np.asarray(probabilities, dtype=np.float32))

    def ensemble_logits(self, image, metadata=None):
        return self.logits

    def occlusion_map(self, image, metadata, target_idx):
        return np.zeros((4, 4), dtype=np.float32)


def _predict_with_probabilities(probabilities):
    image = Image.fromarray(np.full((128, 128, 3), 180, dtype=np.uint8))
    service = InferenceService(engine=_FixedEngine(probabilities), temperature=1.0)
    return service.predict(image)


def test_inference_service_full_pipeline():
    """Verify inference pipeline produces a calibrated prediction and occlusion overlay."""
    # Create synthetic lesion image (RGB 128x128)
    img_data = np.full((128, 128, 3), 180, dtype=np.uint8)
    # Add darker lesion center
    img_data[40:88, 40:88, :] = [100, 50, 40]
    pil_image = Image.fromarray(img_data)

    service = InferenceService(temperature=1.25)
    result = service.predict(pil_image)

    # Assert basic structure
    assert result.top_class in CLASS_NAMES
    assert isinstance(result.top_name, str)
    assert isinstance(result.risk_level, RiskLevel)
    assert 0.0 <= result.raw_confidence <= 1.0
    assert 0.0 <= result.calibrated_confidence <= 1.0
    assert result.temperature == 1.25
    assert 0.0 <= result.uncertainty_score <= 1.0

    # Assert 7 classes sorted descending
    assert len(result.probabilities) == 7
    probs = [p.probability for p in result.probabilities]
    assert np.isclose(sum(probs), 1.0, atol=1e-4)
    assert probs == sorted(probs, reverse=True)

    # Assert heatmap overlay bytes generated
    assert result.saliency_heatmap_bytes is not None
    assert len(result.saliency_heatmap_bytes) > 100


def test_conservative_benign_green_gate_requires_high_confidence():
    result = _predict_with_probabilities([0.01, 0.01, 0.03, 0.01, 0.01, 0.90, 0.03])

    assert result.is_actionable is True
    assert result.routing_zone == "green"


def test_low_confidence_prediction_abstains_and_routes_yellow():
    result = _predict_with_probabilities([0.12, 0.08, 0.18, 0.08, 0.16, 0.30, 0.08])

    assert result.is_actionable is False
    assert result.routing_zone == "yellow"
    assert result.abstention_reason


def test_malignant_prediction_always_routes_red_for_review():
    result = _predict_with_probabilities([0.01, 0.01, 0.01, 0.01, 0.90, 0.05, 0.01])

    assert result.routing_zone == "red"
    assert result.risk_level == RiskLevel.MALIGNANT


def test_mel_threshold_promotion_stays_actionable_red():
    image = Image.fromarray(np.full((128, 128, 3), 180, dtype=np.uint8))
    # nv=0.60, mel=0.35 -> mel_threshold=0.34 promotes mel to urgent red without generic abstention
    probs = [0.01, 0.01, 0.01, 0.01, 0.35, 0.60, 0.01]
    service = InferenceService(engine=_FixedEngine(probs), temperature=1.0, mel_threshold=0.34)
    result = service.predict(image)

    assert result.top_class == "mel"
    assert result.routing_zone == "red"
    assert result.is_actionable is True
    assert result.abstention_reason is None


def test_inference_service_handles_none_temperature():
    probs = [0.01, 0.01, 0.03, 0.01, 0.01, 0.90, 0.03]
    service = InferenceService(engine=_FixedEngine(probs), temperature=None)
    assert service.temperature == 1.0


def test_compact_int8_mode_runs_without_full_ensemble(tmp_path):
    """Verify V3EnsembleEngine works with only eva02_small_int8.onnx bundled (Vercel compact mode)."""
    import shutil
    from pathlib import Path
    from src.infrastructure.ensemble_engine import V3EnsembleEngine

    src_dir = Path(__file__).resolve().parents[1] / "checkpoints" / "v3"
    shutil.copy2(src_dir / "model_v3.json", tmp_path / "model_v3.json")
    shutil.copy2(src_dir / "eva02_small_int8.onnx", tmp_path / "eva02_small_int8.onnx")

    engine = V3EnsembleEngine(model_dir=str(tmp_path))
    assert engine.loaded is True
    assert "compact" in engine.model_version
    assert engine.calibration_temperature >= 1.0
    img = Image.fromarray(np.full((128, 128, 3), 180, dtype=np.uint8))
    logits, occ = engine.run_inference(img, {"age": 42, "sex": "female", "anatomical_site": "back"})
    assert logits.shape == (7,)
    # The occlusion grid is 3x3 since the heatmap cost was cut by a third;
    # the prediction itself is unchanged (verified bit-identical on live photos).
    assert occ.shape == (3, 3)


def test_predict_without_heatmap_skips_occlusion():
    """include_heatmap=False must not run occlusion (most of scan time)
    and must return the identical prediction."""
    class _NoOcclusionEngine(_FixedEngine):
        def occlusion_map(self, image, metadata, target_idx):
            raise AssertionError("occlusion must not run when heatmap is deferred")

    probs = [0.01, 0.01, 0.03, 0.01, 0.01, 0.90, 0.03]
    image = Image.fromarray(np.full((128, 128, 3), 180, dtype=np.uint8))
    service = InferenceService(engine=_NoOcclusionEngine(probs), temperature=1.0)
    result = service.predict(image, include_heatmap=False)
    assert result.top_class == "nv"
    assert result.saliency_heatmap_bytes is None

    with_heatmap = InferenceService(engine=_FixedEngine(probs), temperature=1.0).predict(image)
    assert with_heatmap.top_class == result.top_class
    assert with_heatmap.calibrated_confidence == result.calibrated_confidence
    assert with_heatmap.saliency_heatmap_bytes


def test_heatmap_jpeg_standalone():
    probs = [0.01, 0.01, 0.03, 0.01, 0.01, 0.90, 0.03]
    image = Image.fromarray(np.full((128, 128, 3), 180, dtype=np.uint8))
    service = InferenceService(engine=_FixedEngine(probs), temperature=1.0)
    jpeg = service.heatmap_jpeg(image, None, "nv")
    assert jpeg[:2] == b"\xff\xd8"  # JPEG magic
