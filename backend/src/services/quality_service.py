"""Input quality checks used to fail closed on unusable uploads."""

from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np
from PIL import Image


@dataclass(frozen=True)
class ImageQuality:
    acceptable: bool
    sharpness: float
    contrast: float
    reason: Optional[str] = None
    skin_detected: bool = True
    skin_fraction: float = 1.0


# Below this fraction of skin-coloured pixels the photo is not a close-up of
# skin at all: a document, a slide, a screenshot or a landscape. Measured on
# real lesion photographs, fair and dark skin alike, the fraction is 0.43-1.00;
# a histology slide scores 0.03. 0.10 rejects the non-skin case with room to
# spare without touching a real photograph.
MIN_SKIN_FRACTION = 0.10


def _rgb_to_ycrcb_cr_cb(rgb: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Convert uint8 RGB to OpenCV-compatible (Cr, Cb) planes (BT.601)."""
    f = rgb.astype(np.float32)
    r, g, b = f[:, :, 0], f[:, :, 1], f[:, :, 2]
    y = 0.299 * r + 0.587 * g + 0.114 * b
    cr = np.clip((r - y) * 0.713 + 128.0, 0.0, 255.0)
    cb = np.clip((b - y) * 0.564 + 128.0, 0.0, 255.0)
    return cr, cb


def _rgb_to_hsv_planes(rgb: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Convert uint8 RGB to OpenCV-scale HSV planes: H in [0, 180), S, V in [0, 255]."""
    f = rgb.astype(np.float32)
    r, g, b = f[:, :, 0], f[:, :, 1], f[:, :, 2]
    cmax = np.maximum(np.maximum(r, g), b)
    cmin = np.minimum(np.minimum(r, g), b)
    diff = cmax - cmin

    v = cmax
    s = np.where(cmax > 0.0, (diff / np.where(cmax > 0.0, cmax, 1.0)) * 255.0, 0.0)

    h = np.zeros_like(cmax)
    nz = diff > 0.0
    safe_diff = np.where(nz, diff, 1.0)
    mask_r = nz & (cmax == r)
    mask_g = nz & (cmax == g) & ~mask_r
    mask_b = nz & ~mask_r & ~mask_g
    h = np.where(mask_r, 30.0 * ((g - b) / safe_diff), h)
    h = np.where(mask_g, 60.0 + 30.0 * ((b - r) / safe_diff), h)
    h = np.where(mask_b, 120.0 + 30.0 * ((r - g) / safe_diff), h)
    h = np.mod(h, 180.0)
    return h, s, v


def compute_skin_presence(rgb: np.ndarray) -> Tuple[bool, float]:
    """Estimate skin/cutaneous chromophore presence across Fitzpatrick phototypes I-VI.

    Uses combined YCrCb and HSV color-space representations to decouple luminance
    from chromaticity, allowing robust detection across very fair, olive, and
    deeply pigmented phototypes under varied dermatoscopic lighting.

    Returns:
        Tuple of (skin_detected: bool, skin_fraction: float [0.0, 1.0])
    """
    cr, cb = _rgb_to_ycrcb_cr_cb(rgb)
    h, s, v = _rgb_to_hsv_planes(rgb)

    mask_ycrcb = (cr >= 130) & (cr <= 185) & (cb >= 75) & (cb <= 135)
    mask_hsv = ((h <= 28) | (h >= 165)) & (s >= 20) & (v >= 30)

    skin_mask = mask_ycrcb | (mask_hsv & (cr >= 125))
    skin_fraction = float(np.mean(skin_mask))
    skin_detected = skin_fraction > 0.05

    return skin_detected, round(skin_fraction, 4)


def assess_image_quality(image: Image.Image) -> ImageQuality:
    """Assess image quality and compute observational skin presence in monitoring mode."""
    rgb = np.asarray(image.convert("RGB"), dtype=np.uint8)
    height, width = rgb.shape[:2]

    skin_detected, skin_fraction = compute_skin_presence(rgb)

    if min(height, width) < 128:
        return ImageQuality(
            acceptable=False,
            sharpness=0.0,
            contrast=0.0,
            reason="image resolution is too low",
            skin_detected=skin_detected,
            skin_fraction=skin_fraction,
        )

    f = rgb.astype(np.float64)
    gray = 0.299 * f[:, :, 0] + 0.587 * f[:, :, 1] + 0.114 * f[:, :, 2]
    padded = np.pad(gray, 1, mode="reflect")
    lap = (
        padded[:-2, 1:-1]
        + padded[2:, 1:-1]
        + padded[1:-1, :-2]
        + padded[1:-1, 2:]
        - 4.0 * padded[1:-1, 1:-1]
    )
    sharpness = float(lap.var())
    contrast = float(gray.std())

    if sharpness < 8.0 and contrast > 8.0:
        return ImageQuality(
            acceptable=False,
            sharpness=sharpness,
            contrast=contrast,
            reason="image is too blurry to analyze reliably",
            skin_detected=skin_detected,
            skin_fraction=skin_fraction,
        )

    if contrast < 3.0 and sharpness > 0.5:
        return ImageQuality(
            acceptable=False,
            sharpness=sharpness,
            contrast=contrast,
            reason="image has insufficient visual contrast",
            skin_detected=skin_detected,
            skin_fraction=skin_fraction,
        )

    # Last, so a blurry or flat photo gets the more useful message first.
    if skin_fraction < MIN_SKIN_FRACTION:
        return ImageQuality(
            acceptable=False,
            sharpness=sharpness,
            contrast=contrast,
            reason="No skin was found in this photo. Fill the frame with the spot and try again.",
            skin_detected=skin_detected,
            skin_fraction=skin_fraction,
        )

    return ImageQuality(
        acceptable=True,
        sharpness=sharpness,
        contrast=contrast,
        skin_detected=skin_detected,
        skin_fraction=skin_fraction,
    )