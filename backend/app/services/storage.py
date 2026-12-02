"""Upload storage: streamed to disk with size limit, hashed, stored under a UUID name.

The original filename is kept only as metadata (sanitised) and is never used to
build a filesystem path, which rules out path-traversal attacks. Swap this
module for an S3/GCS implementation in a multi-host deployment (the worker only
needs `open_path`).
"""
from __future__ import annotations

import hashlib
import os
import re
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path

from fastapi import UploadFile

from app.config import Settings
from app.processing.file_detection import ALLOWED_EXTENSIONS, extension_of, sniff_bytes

CHUNK = 1024 * 1024


class UploadRejected(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class StoredFile:
    path: str
    sha256: str
    size: int
    sniffed_type: str | None


def sanitize_filename(name: str | None) -> str:
    name = unicodedata.normalize("NFKC", name or "upload")
    name = name.replace("\\", "/").split("/")[-1]  # drop any directory component
    name = re.sub(r"[\x00-\x1f\x7f]", "", name)
    name = re.sub(r"[^\w.\- ()\[\]&+,@]", "_", name).strip(" .")
    return (name or "upload")[:200]


class LocalStorage:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.root = Path(settings.storage_dir).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _target(self, ext: str) -> Path:
        key = uuid.uuid4().hex
        sub = self.root / key[:2] / key[2:4]
        sub.mkdir(parents=True, exist_ok=True)
        return sub / f"{key}{ext}"

    async def save_upload(self, upload: UploadFile) -> StoredFile:
        filename = sanitize_filename(upload.filename)
        ext = extension_of(filename)
        if ext not in ALLOWED_EXTENSIONS:
            raise UploadRejected("UNSUPPORTED_FILE_TYPE",
                                 f"Extension '{ext or '(none)'}' not allowed. Allowed: {sorted(ALLOWED_EXTENSIONS)}")
        target = self._target(ext)
        digest = hashlib.sha256()
        size = 0
        head = b""
        try:
            with open(target, "wb") as out:
                while chunk := await upload.read(CHUNK):
                    size += len(chunk)
                    if size > self.settings.max_upload_bytes:
                        raise UploadRejected("FILE_TOO_LARGE",
                                             f"File exceeds the {self.settings.max_upload_mb} MB upload limit")
                    if len(head) < 8192:
                        head += chunk[: 8192 - len(head)]
                    digest.update(chunk)
                    out.write(chunk)
            if size == 0:
                raise UploadRejected("EMPTY_FILE", "File is empty")
            sniffed = sniff_bytes(head, filename)
            if sniffed is None:
                raise UploadRejected("UNSUPPORTED_FILE_TYPE",
                                     "File content does not match any supported format (PDF, image, Excel, CSV)")
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        os.chmod(target, 0o640)
        return StoredFile(str(target), digest.hexdigest(), size, sniffed)

    def delete(self, path: str) -> None:
        p = Path(path).resolve()
        if self.root in p.parents:
            p.unlink(missing_ok=True)
