"""Image processing (JPG / PNG / single- and multi-page TIFF) via OCR."""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError

from app.config import Settings
from app.processing.ocr import ocr_image
from app.processing.types import (
    CorruptedFileError,
    EmptyDocumentError,
    FileTooLargeError,
    OCRError,
    PageContent,
    ParsedDocument,
    ProgressCallback,
)

log = logging.getLogger(__name__)


def load_frames(path: str, max_pixels: int, max_frames: int = 3000) -> list[np.ndarray]:
    Image.MAX_IMAGE_PIXELS = max_pixels
    frames: list[np.ndarray] = []
    try:
        with Image.open(path) as im:
            for i, frame in enumerate(ImageSequence.Iterator(im)):
                if i >= max_frames:
                    raise FileTooLargeError(f"Image has more than {max_frames} frames")
                if i == 0:
                    frame = ImageOps.exif_transpose(frame)  # honour camera orientation
                frame.load()
                if frame.mode in ("I;16", "I;16B", "I"):
                    arr = np.asarray(frame, dtype=np.float32)
                    arr = (255 * (arr - arr.min()) / max(float(arr.max() - arr.min()), 1.0)).astype(np.uint8)
                else:
                    arr = np.asarray(frame.convert("L"))
                frames.append(arr)
    except Image.DecompressionBombError as exc:
        raise FileTooLargeError(f"Image too large (decompression bomb guard): {exc}") from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise CorruptedFileError(f"Cannot decode image: {exc}") from exc
    if not frames:
        raise EmptyDocumentError("Image contains no frames")
    return frames


def parse_image(path: str, file_type: str, settings: Settings,
                progress: ProgressCallback | None = None) -> ParsedDocument:
    frames = load_frames(path, settings.max_image_pixels)
    total = len(frames)
    pages: list[PageContent] = []
    warnings: list[str] = []

    def work(item: tuple[int, np.ndarray]) -> PageContent:
        pno, arr = item
        try:
            res = ocr_image(arr, lang=settings.ocr_lang, timeout=settings.ocr_page_timeout_s)
            page = PageContent(pno, res.text, "ocr", round(res.confidence, 1))
            if res.rotated:
                page.warnings.append(f"page rotated {res.rotated} degrees")
            return page
        except OCRError as exc:
            return PageContent(pno, "", "failed", warnings=[str(exc)])

    with ThreadPoolExecutor(max_workers=max(1, min(settings.ocr_workers, total))) as pool:
        for i, page in enumerate(pool.map(work, enumerate(frames, start=1)), start=1):
            pages.append(page)
            warnings.extend(f"page {page.page_number}: {w}" for w in page.warnings if page.method == "failed")
            if progress:
                progress(i, total, "ocr")

    if not any(p.text.strip() for p in pages):
        raise EmptyDocumentError("OCR found no text in the image")
    return ParsedDocument(file_type, pages, warnings=warnings, metadata={"frames": total})
