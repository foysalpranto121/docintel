"""Document processing entry point: dispatch by detected file type."""
from __future__ import annotations

from app.config import Settings
from app.processing.file_detection import IMAGE_TYPES, SPREADSHEET_TYPES
from app.processing.types import ParsedDocument, ProgressCallback, UnsupportedFileError


def parse_file(path: str, file_type: str, settings: Settings,
               progress: ProgressCallback | None = None) -> ParsedDocument:
    if file_type == "pdf":
        from app.processing.pdf import parse_pdf

        return parse_pdf(path, settings, progress)
    if file_type in IMAGE_TYPES:
        from app.processing.image import parse_image

        return parse_image(path, file_type, settings, progress)
    if file_type in SPREADSHEET_TYPES:
        from app.processing.spreadsheet import parse_spreadsheet

        return parse_spreadsheet(path, file_type, settings, progress)
    raise UnsupportedFileError(f"No processor for file type '{file_type}'")
