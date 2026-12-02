"""Page previews for the review UI (PDF page or image frame -> PNG)."""
from __future__ import annotations

import io

from app.config import Settings
from app.processing.file_detection import IMAGE_TYPES


class PreviewUnavailable(Exception):
    def __init__(self, message: str, status: int = 404):
        super().__init__(message)
        self.status = status


def render_preview(path: str, file_type: str, page_number: int, width: int, settings: Settings) -> bytes:
    if page_number < 1:
        raise PreviewUnavailable("Page numbers start at 1", 422)
    if file_type == "pdf":
        import pymupdf

        try:
            with pymupdf.open(path) as doc:
                if doc.needs_pass or page_number > doc.page_count:
                    raise PreviewUnavailable("Page not available")
                page = doc.load_page(page_number - 1)
                zoom = width / max(page.rect.width, 1)
                return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")
        except PreviewUnavailable:
            raise
        except Exception as exc:  # corrupted file
            raise PreviewUnavailable(f"Cannot render this file: {type(exc).__name__}", 422) from exc
    if file_type in IMAGE_TYPES:
        from PIL import Image, ImageOps, ImageSequence

        Image.MAX_IMAGE_PIXELS = settings.max_image_pixels
        try:
            with Image.open(path) as im:
                for i, frame in enumerate(ImageSequence.Iterator(im), start=1):
                    if i == page_number:
                        frame = ImageOps.exif_transpose(frame) if i == 1 else frame
                        frame = frame.convert("L" if frame.mode in ("1", "L", "I;16", "I") else "RGB")
                        if frame.width > width:
                            frame = frame.resize((width, int(frame.height * width / frame.width)))
                        buf = io.BytesIO()
                        frame.save(buf, format="PNG", optimize=True)
                        return buf.getvalue()
        except Exception as exc:
            raise PreviewUnavailable(f"Cannot render this file: {type(exc).__name__}", 422) from exc
        raise PreviewUnavailable("Page not available")
    raise PreviewUnavailable("Spreadsheets have no page image; see the extracted sheet text", 415)
