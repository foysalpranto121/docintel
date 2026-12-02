"""PDF processing: digital text layer first, per-page OCR fallback for scanned pages.

Designed for very large files (1,000+ pages):
* pages are streamed one at a time (constant memory),
* the OCR decision is made per page, so hybrid PDFs (some pages scanned) work,
* OCR runs in a bounded thread pool (Tesseract is an external process, so
  threads give real parallelism without forking inside Celery workers),
* a failed page is recorded as `failed` instead of failing the whole document.
"""
from __future__ import annotations

import logging
from concurrent.futures import Future, ThreadPoolExecutor

import numpy as np
import pymupdf

from app.config import Settings
from app.processing.layout import Word, words_to_text
from app.processing.ocr import ocr_image
from app.processing.types import (
    CorruptedFileError,
    EmptyDocumentError,
    EncryptedFileError,
    FileTooLargeError,
    OCRError,
    PageContent,
    ParsedDocument,
    ProgressCallback,
)

log = logging.getLogger(__name__)
pymupdf.TOOLS.mupdf_display_errors(False)


def text_quality(text: str) -> float:
    """Share of 'normal' characters. Broken font encodings yield garbage text layers."""
    stripped = [c for c in text if not c.isspace()]
    if not stripped:
        return 0.0
    good = sum(1 for c in stripped if c.isalnum() or c in ".,:;-/#$€£%()&'@+*")
    return good / len(stripped)


def _page_words_text(page: pymupdf.Page) -> str:
    words = [Word(w[0], w[1], w[2], w[3], w[4]) for w in page.get_text("words")]
    return words_to_text(words)


def _image_coverage(page: pymupdf.Page) -> float:
    try:
        area = abs(page.rect)
        if not area:
            return 0.0
        covered = sum(abs(pymupdf.Rect(info["bbox"]) & page.rect) for info in page.get_image_info())
        return min(covered / area, 1.0)
    except Exception:
        return 0.0


def _render_gray(page: pymupdf.Page, dpi: int) -> np.ndarray:
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()


def parse_pdf(path: str, settings: Settings, progress: ProgressCallback | None = None) -> ParsedDocument:
    try:
        doc = pymupdf.open(path)
    except Exception as exc:  # pymupdf raises FileDataError / RuntimeError on broken files
        raise CorruptedFileError(f"Cannot open PDF: {exc}") from exc

    with doc:
        if doc.needs_pass and not doc.authenticate(""):
            raise EncryptedFileError("PDF is password protected")
        try:
            page_count = doc.page_count
        except Exception as exc:
            raise CorruptedFileError(f"Cannot read PDF page tree: {exc}") from exc
        if page_count == 0:
            raise EmptyDocumentError("PDF contains no pages")
        if page_count > settings.max_pdf_pages:
            raise FileTooLargeError(f"PDF has {page_count} pages; limit is {settings.max_pdf_pages}")

        pages: dict[int, PageContent] = {}
        warnings: list[str] = []
        futures: dict[int, Future] = {}
        done = 0
        max_in_flight = max(1, settings.ocr_workers) * 2

        def _collect(block: bool) -> None:
            nonlocal done
            for pno in list(futures):
                fut = futures[pno]
                if not block and not fut.done():
                    continue
                digital_text = pages[pno].text if pno in pages else ""
                try:
                    res = fut.result()
                    if len(res.text.strip()) >= len(digital_text.strip()):
                        pages[pno] = PageContent(pno, res.text, "ocr", round(res.confidence, 1))
                        if res.rotated:
                            pages[pno].warnings.append(f"page rotated {res.rotated} degrees")
                except OCRError as exc:
                    warnings.append(f"page {pno}: {exc}")
                    if pno not in pages:
                        pages[pno] = PageContent(pno, "", "failed", warnings=[str(exc)])
                except Exception as exc:  # defensive: never lose the whole document
                    log.exception("OCR crashed on page %s", pno)
                    warnings.append(f"page {pno}: OCR crashed ({type(exc).__name__})")
                    if pno not in pages:
                        pages[pno] = PageContent(pno, "", "failed", warnings=[str(exc)])
                del futures[pno]
                done += 1
                if progress:
                    progress(done, page_count, "ocr")

        with ThreadPoolExecutor(max_workers=max(1, settings.ocr_workers), thread_name_prefix="ocr") as pool:
            for index in range(page_count):
                pno = index + 1
                try:
                    page = doc.load_page(index)
                    text = _page_words_text(page)
                except Exception as exc:
                    warnings.append(f"page {pno}: unreadable ({exc})")
                    pages[pno] = PageContent(pno, "", "failed", warnings=[str(exc)])
                    done += 1
                    continue

                has_good_text = len(text.strip()) >= settings.ocr_min_text_chars and text_quality(text) > 0.6
                needs_ocr = not has_good_text or (len(text) < 300 and _image_coverage(page) > 0.5)
                if has_good_text:
                    pages[pno] = PageContent(pno, text, "digital")
                if needs_ocr:
                    try:
                        img = _render_gray(page, settings.ocr_dpi)
                    except Exception as exc:
                        warnings.append(f"page {pno}: render failed ({exc})")
                        pages.setdefault(pno, PageContent(pno, text, "failed", warnings=[str(exc)]))
                        done += 1
                        continue
                    futures[pno] = pool.submit(
                        ocr_image, img, lang=settings.ocr_lang, timeout=settings.ocr_page_timeout_s
                    )
                    # Back-pressure: bound rendered pages held in memory.
                    while len(futures) >= max_in_flight:
                        _collect_one_blocking(futures, _collect)
                else:
                    done += 1
                    if progress and (pno % 25 == 0 or pno == page_count):
                        progress(done, page_count, "text_extraction")
            _collect(block=True)

        ordered = [pages[p] for p in sorted(pages)]
        if not any(p.text.strip() for p in ordered):
            raise EmptyDocumentError("No text could be extracted from any page (blank or unreadable scan)")
        metadata = {k: v for k, v in (doc.metadata or {}).items() if v}
        return ParsedDocument("pdf", ordered, warnings=warnings, metadata=metadata)


def _collect_one_blocking(futures: dict[int, Future], collect) -> None:
    """Wait for the oldest in-flight OCR job, then harvest finished ones."""
    oldest = next(iter(futures.values()))
    try:
        oldest.result()
    except Exception:
        pass  # surfaced by collect()
    collect(block=False)
