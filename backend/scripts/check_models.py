"""Build guard: verify the active ONNX model artifact(s) are real files, not Git LFS pointers."""
import pathlib
import sys

COMPACT_MODEL = "eva02_small_int8.onnx"
ALL_MODELS = ("convnextv2_tiny.onnx", "effnetv2_s.onnx", "eva02_small_int8.onnx")

root = pathlib.Path(__file__).resolve().parent.parent / "checkpoints" / "v3"
cfg = root / "model_v3.json"
if not cfg.is_file():
    sys.exit("model_v3.json missing in checkpoints/v3/")

compact = root / COMPACT_MODEL
if not compact.is_file() or compact.stat().st_size < 1_000_000:
    sys.exit(f"Compact INT8 model missing or Git LFS pointer: {COMPACT_MODEL}")

present = [n for n in ALL_MODELS if (root / n).is_file()]
bad = [n for n in present if (root / n).stat().st_size < 1_000_000]
if bad:
    sys.exit(f"Model files are Git LFS pointers (enable Git LFS on the host): {bad}")

print(f"v3 model files OK ({len(present)}/{len(ALL_MODELS)} bundled: {present})")
