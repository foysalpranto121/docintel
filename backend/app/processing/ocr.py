"""OCR with Tesseract plus image pre-processing for poor-quality scans.

Pre-processing pipeline (each step is cheap, < ~150 ms on a 300 DPI page):
grayscale -> upscale small images -> median denoise -> contrast normalisation
-> deskew (projection-profile search). If the first pass yields low confidence
we retry once with orientation detection (90/180/270 rotated scans) and with
adaptive binarisation (uneven lighting / shadows) and keep the best result.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

import cv2
import numpy as np
import pytesseract
from pytesseract import Output

from app.processing.layout import Word, words_to_text
from app.processing.types import OCRError

# Each tesseract process single-threaded: we parallelise across pages instead.
os.environ.setdefault("OMP_THREAD_LIMIT", "1")

LOW_CONFIDENCE = 55.0


@dataclass
class OCRResult:
    text: str
    confidence: float  # mean word confidence 0..100
    rotated: int = 0
    deskew_angle: float = 0.0
    variant: str = "standard"


def to_gray(img: np.ndarray) -> np.ndarray:
    if img.ndim == 2:
        return img
    if img.shape[2] == 4:
        return cv2.cvtColor(img, cv2.COLOR_RGBA2GRAY)
    return cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)


def rotate_bound(img: np.ndarray, angle: float, border: int = 255) -> np.ndarray:
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT,
                          borderValue=border)


def estimate_skew(gray: np.ndarray, max_angle: float = 6.0) -> float:
    """Projection-profile skew estimate in degrees (positive = rotate CCW to fix)."""
    h, w = gray.shape[:2]
    scale = 900.0 / max(w, 1)
    small = cv2.resize(gray, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA) if scale < 1 else gray
    _, binary = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    if binary.mean() < 1.0:  # blank page
        return 0.0

    def score(angle: float) -> float:
        rot = rotate_bound(binary, angle, border=0)
        proj = rot.sum(axis=1, dtype=np.float64)
        return float(np.sum(np.diff(proj) ** 2))

    coarse = np.arange(-max_angle, max_angle + 0.01, 0.5)
    best = max(coarse, key=score)
    fine = np.arange(best - 0.5, best + 0.51, 0.1)
    best = max(fine, key=score)
    return float(round(best, 2))


def remove_rule_lines(gray: np.ndarray) -> np.ndarray:
    """Erase long horizontal/vertical table rules. Rules touching digits are a
    major source of OCR digit errors on invoices (e.g. the line above totals)."""
    h, w = gray.shape[:2]
    _, inv = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    # Kernels are much longer than any glyph stroke (titles at 300 DPI are < ~100 px tall),
    # so only genuine rules are removed, never the strokes of I, l, 1, T ...
    horiz = cv2.morphologyEx(inv, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(150, w // 20), 1)))
    vert = cv2.morphologyEx(inv, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(150, h // 15))))
    mask = cv2.dilate(cv2.bitwise_or(horiz, vert), np.ones((3, 3), np.uint8))
    if not mask.any():
        return gray
    out = gray.copy()
    out[mask > 0] = 255
    return out


def preprocess(img: np.ndarray, *, deskew: bool = True) -> tuple[np.ndarray, float]:
    gray = to_gray(img)
    h, w = gray.shape[:2]
    # Tesseract works best with ~30px x-height; upscale low-resolution captures.
    if w < 1700:
        factor = min(2.5, 2000.0 / max(w, 1))
        gray = cv2.resize(gray, None, fx=factor, fy=factor, interpolation=cv2.INTER_CUBIC)
    gray = cv2.medianBlur(gray, 3)
    gray = cv2.normalize(gray, None, 0, 255, cv2.NORM_MINMAX)
    angle = 0.0
    if deskew:
        angle = estimate_skew(gray)
        if abs(angle) >= 0.3:
            gray = rotate_bound(gray, angle)
    gray = remove_rule_lines(gray)
    return gray, angle


def _run_tesseract(img: np.ndarray, lang: str, psm: int, timeout: int) -> tuple[str, float]:
    try:
        data = pytesseract.image_to_data(
            img, lang=lang, config=f"--oem 1 --psm {psm}", output_type=Output.DICT, timeout=timeout
        )
    except RuntimeError as exc:  # pytesseract raises RuntimeError on timeout
        raise OCRError(f"OCR timed out after {timeout}s") from exc
    except pytesseract.TesseractError as exc:
        raise OCRError(f"Tesseract failed: {exc}") from exc
    words: list[Word] = []
    confs: list[float] = []
    for i, txt in enumerate(data["text"]):
        conf = float(data["conf"][i])
        if conf < 0 or not txt.strip():
            continue
        left, top, width, height = (data[k][i] for k in ("left", "top", "width", "height"))
        words.append(Word(left, top, left + width, top + height, txt))
        confs.append(conf)
    text = words_to_text(words)
    return text, (float(np.mean(confs)) if confs else 0.0)


def _detect_rotation(gray: np.ndarray, timeout: int) -> int:
    try:
        osd = pytesseract.image_to_osd(gray, config="--psm 0", output_type=Output.DICT, timeout=timeout)
        return int(osd.get("rotate", 0)) % 360
    except Exception:  # OSD fails on sparse pages; not fatal
        return 0


def ocr_image(img: np.ndarray, *, lang: str = "eng", psm: int = 6, timeout: int = 90) -> OCRResult:
    """OCR an image (numpy array, gray or RGB) with adaptive retries."""
    gray, angle = preprocess(img)
    text, conf = _run_tesseract(gray, lang, psm, timeout)
    best = OCRResult(text, conf, 0, angle, "standard")
    if conf >= LOW_CONFIDENCE and len(text) > 30:
        return best

    # Retry 1: page may be rotated by 90/180/270 degrees.
    rotation = _detect_rotation(gray, timeout)
    if rotation:
        rot_map = {90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_COUNTERCLOCKWISE}
        rotated = cv2.rotate(gray, rot_map[rotation])
        r_text, r_conf = _run_tesseract(rotated, lang, psm, timeout)
        if r_conf > best.confidence:
            best = OCRResult(r_text, r_conf, rotation, angle, "rotated")
            gray = rotated

    # Retry 2: adaptive binarisation for uneven lighting / low contrast.
    if best.confidence < LOW_CONFIDENCE:
        binar = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 15)
        b_text, b_conf = _run_tesseract(binar, lang, psm, timeout)
        if b_conf > best.confidence:
            best = OCRResult(b_text, b_conf, best.rotated, angle, "adaptive_threshold")
    return best
