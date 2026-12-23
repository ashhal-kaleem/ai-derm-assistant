"""Explainable AI renderer for occlusion-sensitivity maps."""

import io
import numpy as np
from PIL import Image


def _jet_colormap_lut() -> np.ndarray:
    """Build a 256x3 uint8 RGB Jet colormap matching OpenCV COLORMAP_JET."""
    x = np.linspace(0.0, 1.0, 256, dtype=np.float32)
    r = np.clip(1.5 - np.abs(4.0 * x - 3.0), 0.0, 1.0)
    g = np.clip(1.5 - np.abs(4.0 * x - 2.0), 0.0, 1.0)
    b = np.clip(1.5 - np.abs(4.0 * x - 1.0), 0.0, 1.0)
    return (np.stack([r, g, b], axis=1) * 255.0).astype(np.uint8)


_JET_LUT = _jet_colormap_lut()


def normalize_saliency_map(saliency: np.ndarray) -> np.ndarray:
    """Normalize a 2D occlusion-sensitivity map to range [0.0, 1.0]."""
    saliency = np.maximum(saliency, 0)
    max_val = np.max(saliency)
    if max_val > 1e-7:
        saliency = saliency / max_val
    else:
        saliency = np.zeros_like(saliency)
    return saliency


def generate_occlusion_overlay(
    image_rgb: np.ndarray,
    saliency_2d: np.ndarray,
    alpha: float = 0.45,
) -> np.ndarray:
    """Overlay a 2D occlusion-sensitivity map onto an RGB image.

    Args:
        image_rgb: Source image array of shape (H, W, 3) with values in [0, 255].
        saliency_2d: 2D occlusion-sensitivity map of shape (h, w).
        alpha: Blending weight for heatmap overlay (0.0 to 1.0).

    Returns:
        Blended RGB uint8 image array of shape (H, W, 3).
    """
    h, w = image_rgb.shape[:2]
    norm_cam = normalize_saliency_map(saliency_2d).astype(np.float32)

    resized_img = Image.fromarray(norm_cam, mode="F").resize((w, h), Image.Resampling.BICUBIC)
    resized_cam = np.clip(np.asarray(resized_img, dtype=np.float32), 0.0, 1.0)

    cam_uint8 = np.uint8(255 * resized_cam)
    heatmap_rgb = _JET_LUT[cam_uint8]

    image_float = image_rgb.astype(np.float32)
    heatmap_float = heatmap_rgb.astype(np.float32)
    blended = alpha * heatmap_float + (1.0 - alpha) * image_float
    return np.clip(blended, 0, 255).astype(np.uint8)


def image_to_png_bytes(image_np: np.ndarray) -> bytes:
    """Encode an RGB uint8 image array to PNG byte stream."""
    pil_img = Image.fromarray(image_np)
    buf = io.BytesIO()
    pil_img.save(buf, format="PNG")
    return buf.getvalue()


def image_to_jpeg_bytes(image_np: np.ndarray, quality: int = 85) -> bytes:
    """Encode an RGB uint8 image array to JPEG. Same pixels, a tenth of the bytes."""
    pil_img = Image.fromarray(image_np)
    buf = io.BytesIO()
    pil_img.save(buf, format="JPEG", quality=quality, optimize=False)
    return buf.getvalue()
