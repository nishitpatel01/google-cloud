"""Deterministic pre-LLM / pre-Vision image quality gate using PyMuPDF (zero Pillow/OpenCV)."""

from __future__ import annotations

import math
import time
from typing import Literal

import pymupdf

from app.core.models import ImageQualityMetrics, QualityThresholds

MAX_SAMPLE_DIM = 320

_IMAGE_MAGIC: tuple[tuple[bytes, Literal["png", "jpeg", "webp"], str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
    (b"\xff\xd8\xff", "jpeg", "image/jpeg"),
)


def detect_image_format(data: bytes) -> tuple[Literal["png", "jpeg", "webp"], str]:
    """Validate image magic bytes and return (filetype, mime_type)."""
    if not data or len(data) < 12:
        raise ValueError("Image payload is empty or truncated.")
    for magic, ext, mime in _IMAGE_MAGIC:
        if data.startswith(magic):
            return ext, mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    raise ValueError("Unsupported image format; upload a valid PNG, JPEG, or WEBP file.")


def assess_image_quality(
    data: bytes,
    *,
    thresholds: QualityThresholds | None = None,
) -> ImageQualityMetrics:
    """Compute brightness, contrast, clipping, and Laplacian-variance blur (~20 ms, pure PyMuPDF)."""
    t0 = time.perf_counter()
    th = thresholds or QualityThresholds()
    ext, _ = detect_image_format(data)

    # Extract true pixel dimensions (doc[0].rect uses 72pt/96dpi PDF points, which scales 0.75x)
    raw_pix: pymupdf.Pixmap | None = None
    try:
        raw_pix = pymupdf.Pixmap(data)
        orig_w, orig_h = int(raw_pix.width), int(raw_pix.height)
    except Exception:
        orig_w, orig_h = 0, 0

    doc = pymupdf.open(stream=data, filetype=ext)
    try:
        if doc.page_count < 1:
            raise ValueError("Image contains no decodable frame.")
        page = doc[0]
        if orig_w <= 0 or orig_h <= 0:
            orig_w = int(round(page.rect.width * 96.0 / 72.0))
            orig_h = int(round(page.rect.height * 96.0 / 72.0))
        if orig_w <= 0 or orig_h <= 0:
            raise ValueError("Image has zero dimensions.")

        if (
            raw_pix is not None
            and raw_pix.colorspace is not None
            and not raw_pix.alpha
            and max(orig_w, orig_h) <= MAX_SAMPLE_DIM
        ):
            pix = pymupdf.Pixmap(pymupdf.csGRAY, raw_pix) if raw_pix.n != 1 else raw_pix
        else:
            scale = min(1.0, MAX_SAMPLE_DIM / float(max(page.rect.width, page.rect.height)))
            pix = page.get_pixmap(
                colorspace=pymupdf.csGRAY,
                matrix=pymupdf.Matrix(scale, scale),
                alpha=False,
            )
        w, h = pix.width, pix.height
        raw = pix.samples  # bytes of length w * h (stride == w for alpha=False csGRAY)
    finally:
        doc.close()

    n = w * h
    if n < 9:
        raise ValueError("Downsampled image is too small for quality analysis.")

    # Brightness, contrast, and extreme clipping via 256-bin histogram (fast in CPython)
    hist = [0] * 256
    for val in raw:
        hist[val] += 1

    total = sum(i * c for i, c in enumerate(hist))
    mean = total / n
    var = sum(c * (i - mean) * (i - mean) for i, c in enumerate(hist)) / n
    std = math.sqrt(max(0.0, var))
    dark_ratio = sum(hist[:12]) / n
    bright_ratio = sum(hist[245:]) / n

    # 4-neighbor Laplacian variance over interior pixels
    lap_sum = 0.0
    lap_sq = 0.0
    lap_n = (w - 2) * (h - 2)
    stride = w
    for y in range(1, h - 1):
        row = y * stride
        up = row - stride
        dn = row + stride
        for x in range(1, w - 1):
            idx = row + x
            lap = raw[up + x] + raw[dn + x] + raw[idx - 1] + raw[idx + 1] - (raw[idx] << 2)
            lap_sum += lap
            lap_sq += lap * lap

    lap_mean = lap_sum / lap_n
    blur_score = max(0.0, (lap_sq / lap_n) - (lap_mean * lap_mean))

    reasons: list[str] = []
    if orig_w < th.min_width or orig_h < th.min_height:
        reasons.append(f"Resolution {orig_w}x{orig_h} below minimum {th.min_width}x{th.min_height}")
    if mean < th.min_brightness:
        reasons.append(f"Underexposed frame (brightness {mean:.1f} < {th.min_brightness:.1f})")
    if mean > th.max_brightness:
        reasons.append(f"Overexposed frame (brightness {mean:.1f} > {th.max_brightness:.1f})")
    if std < th.min_contrast_std:
        reasons.append(f"Low contrast (std {std:.1f} < {th.min_contrast_std:.1f})")
    if blur_score < th.min_blur_score:
        reasons.append(f"Motion blur / out-of-focus (Laplacian variance {blur_score:.1f} < {th.min_blur_score:.1f})")

    return ImageQualityMetrics(
        width=orig_w,
        height=orig_h,
        brightness_mean=round(mean, 2),
        contrast_std=round(std, 2),
        blur_score=round(blur_score, 2),
        dark_pixel_ratio=round(dark_ratio, 4),
        bright_pixel_ratio=round(bright_ratio, 4),
        passed=not reasons,
        reasons=reasons,
        latency_ms=max(1, int((time.perf_counter() - t0) * 1000)),
    )
