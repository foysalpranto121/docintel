"""Spreadsheet parsing: XLSX / XLS (all sheets) and CSV (encoding + delimiter sniffing)."""
from __future__ import annotations

import csv
import datetime as dt
import io
import math
import zipfile
from typing import Any

import pandas as pd
from charset_normalizer import from_bytes

from app.config import Settings
from app.extraction.columns import looks_like_header
from app.processing.types import (
    CorruptedFileError,
    EmptyDocumentError,
    FileTooLargeError,
    PageContent,
    ParsedDocument,
    ProgressCallback,
    TableData,
)

MAX_TEXT_ROWS_PER_SHEET = 20_000


def guard_zip_bomb(path: str, max_uncompressed_bytes: int) -> None:
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
    except zipfile.BadZipFile as exc:
        raise CorruptedFileError(f"Corrupted XLSX container: {exc}") from exc
    total = sum(i.file_size for i in infos)
    if total > max_uncompressed_bytes:
        raise FileTooLargeError(f"XLSX expands to {total // 2**20} MB; limit {max_uncompressed_bytes // 2**20} MB")
    for info in infos:
        if info.compress_size and info.file_size > 50 * 2**20 and info.file_size / info.compress_size > 200:
            raise FileTooLargeError(f"Suspicious compression ratio in {info.filename} (zip bomb guard)")


def _detect_encoding(raw: bytes) -> str:
    """BOM -> UTF-8 -> Windows-1252 (Excel's default 'CSV' on Windows) -> statistical guess."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    for enc in ("utf-8", "cp1252"):
        try:
            raw.decode(enc)
            return enc
        except UnicodeDecodeError:
            continue
    best = from_bytes(raw).best()
    return best.encoding if best else "latin-1"


def read_csv(path: str) -> tuple[pd.DataFrame, list[str]]:
    with open(path, "rb") as fh:
        raw = fh.read(256 * 1024)
    if not raw.strip():
        raise EmptyDocumentError("CSV file is empty")
    encoding = _detect_encoding(raw)
    sample = raw.decode(encoding, errors="replace")
    try:
        delimiter = csv.Sniffer().sniff(sample[:20_000], delimiters=",;\t|").delimiter
    except csv.Error:
        delimiter = ","
    bad_lines: list[str] = []

    def on_bad(line: list[str]) -> None:
        bad_lines.append(delimiter.join(line)[:120])
        return None

    try:
        df = pd.read_csv(
            path, sep=delimiter, header=None, dtype=str, encoding=encoding, engine="python",
            on_bad_lines=on_bad, skip_blank_lines=True, keep_default_na=False,
        )
    except (pd.errors.ParserError, UnicodeDecodeError, ValueError) as exc:
        raise CorruptedFileError(f"Cannot parse CSV: {exc}") from exc
    df = df.replace({"": None})
    warnings = [f"{len(bad_lines)} malformed CSV line(s) skipped"] if bad_lines else []
    return df, warnings


def _clean_value(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    if v is pd.NaT:
        return None
    if isinstance(v, pd.Timestamp):
        return v.date().isoformat()
    if isinstance(v, (dt.datetime,)):
        return v.date().isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, str):
        s = v.strip().lstrip("﻿")
        return s or None
    return v


def detect_header_row(df: pd.DataFrame, scan_rows: int = 25) -> int:
    best_idx, best_score = 0, float("-inf")
    for idx in range(min(scan_rows, len(df))):
        row = [_clean_value(v) for v in df.iloc[idx].tolist()]
        filled = [v for v in row if v is not None]
        if not filled:
            continue
        known = sum(1 for v in filled if isinstance(v, str) and looks_like_header(v))
        texty = sum(1 for v in filled if isinstance(v, str) and not _is_number(v))
        numeric = sum(1 for v in filled if isinstance(v, (int, float)) or (isinstance(v, str) and _is_number(v)))
        score = known * 3 + texty * 0.5 - numeric * 1.5
        if score > best_score:
            best_idx, best_score = idx, score
    return best_idx


def _is_number(s: str) -> bool:
    try:
        float(str(s).replace(",", ""))
        return True
    except ValueError:
        return False


def _unique_columns(raw: list[Any]) -> list[str]:
    cols: list[str] = []
    seen: dict[str, int] = {}
    for i, c in enumerate(raw):
        name = str(_clean_value(c) or f"column_{i + 1}")
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
        else:
            seen[name] = 1
        cols.append(name)
    return cols


def sheet_to_table(sheet_name: str, df: pd.DataFrame) -> tuple[TableData | None, str]:
    df = df.dropna(how="all").dropna(axis=1, how="all")  # keep original row labels for traceability
    if df.empty:
        return None, f"Sheet: {sheet_name}\n(empty)"
    header_pos = detect_header_row(df.reset_index(drop=True))
    columns = _unique_columns(df.iloc[header_pos].tolist())
    rows: list[dict[str, Any]] = []
    row_numbers: list[int] = []
    for label, series in df.iloc[header_pos + 1:].iterrows():
        values = [_clean_value(v) for v in series.tolist()]
        if all(v is None for v in values):
            continue
        rows.append(dict(zip(columns, values)))
        row_numbers.append(int(label) + 1)
    lines = [f"Sheet: {sheet_name}", " | ".join(columns)]
    for row in rows[:MAX_TEXT_ROWS_PER_SHEET]:
        lines.append(" | ".join("" if v is None else str(v) for v in row.values()))
    if len(rows) > MAX_TEXT_ROWS_PER_SHEET:
        lines.append(f"... {len(rows) - MAX_TEXT_ROWS_PER_SHEET} more rows")
    return TableData(sheet_name, columns, rows, int(df.index[header_pos]), row_numbers), "\n".join(lines)


def parse_spreadsheet(path: str, file_type: str, settings: Settings,
                      progress: ProgressCallback | None = None) -> ParsedDocument:
    warnings: list[str] = []
    if file_type == "csv":
        df, warnings = read_csv(path)
        frames = {"CSV": df}
    else:
        if file_type == "xlsx":
            guard_zip_bomb(path, settings.max_spreadsheet_uncompressed_mb * 2**20)
        engine = "openpyxl" if file_type == "xlsx" else "xlrd"
        try:
            frames = pd.read_excel(path, sheet_name=None, header=None, dtype=object, engine=engine)
        except (FileTooLargeError, EmptyDocumentError):
            raise
        except Exception as exc:  # openpyxl/xlrd raise many different types on broken files
            raise CorruptedFileError(f"Cannot read {file_type.upper()} workbook: {exc}") from exc

    pages: list[PageContent] = []
    tables: list[TableData] = []
    for i, (sheet_name, df) in enumerate(frames.items(), start=1):
        table, text = sheet_to_table(str(sheet_name), df)
        if table is None:
            warnings.append(f"sheet '{sheet_name}' is empty")
        else:
            tables.append(table)
        pages.append(PageContent(i, text, "spreadsheet", sheet_name=str(sheet_name)))
        if progress:
            progress(i, len(frames), "spreadsheet_parsing")
    if not tables:
        raise EmptyDocumentError("Spreadsheet contains no data")
    return ParsedDocument(file_type, pages, tables=tables, warnings=warnings,
                          metadata={"sheets": [p.sheet_name for p in pages]})


def dataframe_from_bytes(data: bytes) -> pd.DataFrame:  # small helper for tests
    return pd.read_csv(io.BytesIO(data), header=None, dtype=str)
