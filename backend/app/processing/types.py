"""Shared data structures and error taxonomy for the processing layer."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

ProgressCallback = Callable[[int, int, str], None]  # (done, total, stage)


@dataclass
class PageContent:
    page_number: int
    text: str
    method: str  # digital | ocr | spreadsheet | failed
    ocr_confidence: float | None = None
    sheet_name: str | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass
class TableData:
    sheet_name: str
    columns: list[str]
    rows: list[dict[str, Any]]
    header_row_index: int  # 0-based row index of the detected header within the sheet
    row_numbers: list[int] = field(default_factory=list)  # 1-based sheet row number of each data row


@dataclass
class ParsedDocument:
    file_type: str
    pages: list[PageContent]
    tables: list[TableData] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def page_count(self) -> int:
        return len(self.pages)

    @property
    def ocr_page_count(self) -> int:
        return sum(1 for p in self.pages if p.method == "ocr")


class ProcessingError(Exception):
    """Base error. `retryable` decides whether the job queue retries it."""

    code = "PROCESSING_ERROR"
    retryable = False

    def __init__(self, message: str, *, code: str | None = None, retryable: bool | None = None):
        super().__init__(message)
        if code:
            self.code = code
        if retryable is not None:
            self.retryable = retryable


class UnsupportedFileError(ProcessingError):
    code = "UNSUPPORTED_FILE_TYPE"


class CorruptedFileError(ProcessingError):
    code = "CORRUPTED_FILE"


class EncryptedFileError(ProcessingError):
    code = "ENCRYPTED_FILE"


class FileTooLargeError(ProcessingError):
    code = "FILE_TOO_LARGE"


class EmptyDocumentError(ProcessingError):
    code = "EMPTY_DOCUMENT"


class OCRError(ProcessingError):
    code = "OCR_FAILED"
    retryable = True
