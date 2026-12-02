"""Content-based file type detection (magic bytes), never trusting the extension alone."""
from __future__ import annotations

import os
import zipfile
from dataclasses import dataclass

from app.processing.types import CorruptedFileError, UnsupportedFileError

ALLOWED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".xlsx", ".xls", ".csv"}

MIME_TYPES = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "tiff": "image/tiff",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xls": "application/vnd.ms-excel",
    "csv": "text/csv",
}

IMAGE_TYPES = {"png", "jpg", "tiff"}
SPREADSHEET_TYPES = {"xlsx", "xls", "csv"}

_EXT_FAMILY = {
    ".pdf": "pdf", ".png": "png", ".jpg": "jpg", ".jpeg": "jpg", ".tif": "tiff", ".tiff": "tiff",
    ".xlsx": "xlsx", ".xls": "xls", ".csv": "csv",
}


@dataclass
class DetectedType:
    file_type: str
    mime_type: str
    extension_mismatch: bool = False


def extension_of(filename: str) -> str:
    return os.path.splitext(filename or "")[1].lower()


def sniff_bytes(head: bytes, filename: str) -> str | None:
    """Return detected file type from the first bytes, or None if unknown."""
    if not head:
        return None
    if head[:1024].find(b"%PDF-") != -1:
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"II*\x00") or head.startswith(b"MM\x00*"):
        return "tiff"
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "xls"  # OLE2 compound document (legacy Excel)
    if head.startswith(b"PK\x03\x04"):
        return "zip"  # resolved to xlsx after inspecting the archive
    # Text formats: only CSV is allowed, and only by extension + text heuristics.
    if extension_of(filename) == ".csv" and b"\x00" not in head[:8192]:
        return "csv"
    return None


def detect_file_type(path: str, filename: str) -> DetectedType:
    """Detect a stored file's type. Raises UnsupportedFileError/CorruptedFileError."""
    with open(path, "rb") as fh:
        head = fh.read(8192)
    if not head:
        raise CorruptedFileError("File is empty", code="EMPTY_FILE")
    kind = sniff_bytes(head, filename)
    if kind == "zip":
        kind = _inspect_zip(path)
    if kind is None:
        raise UnsupportedFileError(
            "Unsupported or unrecognised file content. Allowed: PDF, JPG, PNG, TIFF, XLSX, XLS, CSV"
        )
    ext_family = _EXT_FAMILY.get(extension_of(filename))
    return DetectedType(kind, MIME_TYPES[kind], extension_mismatch=ext_family is not None and ext_family != kind)


def _inspect_zip(path: str) -> str | None:
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
    except zipfile.BadZipFile as exc:
        raise CorruptedFileError(f"Corrupted ZIP/XLSX container: {exc}") from exc
    if "xl/workbook.xml" in names or any(n.startswith("xl/") for n in names):
        return "xlsx"
    return None
