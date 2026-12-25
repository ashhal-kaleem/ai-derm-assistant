"""Batched execution: same validated config, far fewer ONNX runs.

Production /predict timed out on Vercel (2026-12-25) because every TTA
view and occlusion patch was its own sequential ONNX run (22 per
prediction). The export has a dynamic batch axis, so views/patches now
run batched. These tests pin the run count and batch shapes with a fake
session; they do not need the LFS model files.
"""

import numpy as np
from PIL import Image

from src.infrastructure.ensemble_engine import V3EnsembleEngine


class FakeSession:
    """Records every run's input shapes and returns deterministic logits."""

    def __init__(self):
        self.calls = []

    def run(self, _outputs, inputs):
        image, meta = inputs["image"], inputs["meta"]
        self.calls.append((image.shape, meta.shape))
        # Logits depend only on the row's mean pixel value, so batched and
        # one-by-one execution must agree exactly.
        means = image.reshape(image.shape[0], -1).mean(axis=1)
        logits = np.zeros((image.shape[0], 7), dtype=np.float32)
        logits[:, 0] = means
        logits[:, 1] = -means
        return [logits]


def make_engine(session, member_name="eva02_small"):
    engine = V3EnsembleEngine.__new__(V3EnsembleEngine)
    engine.worker_url = None
    engine.sessions = {member_name: session}
    engine.active_members = [{"name": member_name, "input_size": 64}]
    engine.config = {
        "members": [{"name": member_name, "input_size": 64}],
        "preprocess": {"pre_resize": 96, "sog_power": 6},
        "tta": ["identity", "hflip", "vflip", "transpose"],
        "meta_schema": {
            "localizations": ["back", "unknown"],
            "meta_dim": 6,
            "age_scale": 90.0,
            "sex": ["male", "female"],
        },
        "occlusion": {"member": "effnetv2_s", "grid": 3},
    }
    engine.model_version = "test"
    return engine


def test_member_logits_batches_views_in_one_run():
    session = FakeSession()
    engine = make_engine(session)
    batch = np.random.default_rng(0).normal(size=(4, 3, 64, 64)).astype(np.float32)
    meta = np.zeros((1, 6), dtype=np.float32)

    out = engine._member_logits("eva02_small", batch, meta)

    assert out.shape == (4, 7)
    # One run, image and meta both batched to 4.
    assert session.calls == [((4, 3, 64, 64), (4, 6))]


def test_member_logits_chunks_large_batches():
    session = FakeSession()
    engine = make_engine(session)
    batch = np.zeros((10, 3, 64, 64), dtype=np.float32)
    meta = np.zeros((1, 6), dtype=np.float32)

    out = engine._member_logits("eva02_small", batch, meta)

    assert out.shape == (10, 7)
    # Occlusion-sized batch: chunked by 5 to bound peak memory.
    assert [c[0][0] for c in session.calls] == [5, 5]
    assert all(c[1][0] == c[0][0] for c in session.calls)


def test_batched_logits_match_one_by_one():
    batch = np.random.default_rng(1).normal(size=(4, 3, 64, 64)).astype(np.float32)
    meta = np.zeros((1, 6), dtype=np.float32)

    batched = make_engine(FakeSession())._member_logits("eva02_small", batch, meta)

    session = FakeSession()
    engine = make_engine(session)
    rows = [engine._member_logits("eva02_small", batch[i:i + 1], meta) for i in range(4)]
    one_by_one = np.concatenate(rows, axis=0)

    np.testing.assert_array_equal(batched, one_by_one)


def test_ensemble_logits_one_run_per_member():
    session = FakeSession()
    engine = make_engine(session)
    image = Image.new("RGB", (128, 128), color=(180, 120, 90))

    logits = engine.ensemble_logits(image, {"age": 30, "sex": "female", "anatomical_site": "back"})

    assert logits.shape == (7,)
    # 4 TTA views in a single run for the single active member.
    assert session.calls == [((4, 3, 64, 64), (4, 6))]


def test_occlusion_map_prefers_int8_member_and_chunks():
    session = FakeSession()
    engine = make_engine(session)  # only eva02_small loaded; config prefers effnetv2_s
    image = Image.new("RGB", (128, 128), color=(180, 120, 90))

    saliency = engine.occlusion_map(image, {"age": 30}, target_idx=0)

    assert saliency.shape == (3, 3)
    # 1 base + 9 patches = 10 rows, chunked 5 + 5.
    assert [c[0][0] for c in session.calls] == [5, 5]
