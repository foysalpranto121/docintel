"""Layout-preserving text reconstruction from word bounding boxes.

Both digital PDFs (PyMuPDF words) and OCR output (Tesseract word boxes) go
through the same function, so downstream extraction sees one consistent text
representation regardless of whether a page was scanned:

* words are grouped into visual lines by vertical overlap,
* large horizontal gaps become a 3-space "column separator",
* large vertical gaps become a blank line.
"""
from __future__ import annotations

from dataclasses import dataclass
from statistics import median


@dataclass(slots=True)
class Word:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str


COLUMN_GAP = "   "


def words_to_text(words: list[Word]) -> str:
    words = [w for w in words if w.text and w.text.strip()]
    if not words:
        return ""
    heights = [w.y1 - w.y0 for w in words if w.y1 > w.y0]
    med_h = median(heights) if heights else 10.0
    char_ws = [(w.x1 - w.x0) / max(len(w.text), 1) for w in words if w.x1 > w.x0]
    char_w = median(char_ws) if char_ws else med_h * 0.5

    lines: list[dict] = []
    for w in sorted(words, key=lambda w: ((w.y0 + w.y1) / 2, w.x0)):
        cy = (w.y0 + w.y1) / 2
        if lines and abs(cy - lines[-1]["cy"]) <= med_h * 0.55:
            line = lines[-1]
            line["words"].append(w)
            n = len(line["words"])
            line["cy"] = line["cy"] + (cy - line["cy"]) / n
            line["bottom"] = max(line["bottom"], w.y1)
        else:
            lines.append({"cy": cy, "top": w.y0, "bottom": w.y1, "words": [w]})

    out: list[str] = []
    prev_bottom: float | None = None
    for line in lines:
        if prev_bottom is not None and line["top"] - prev_bottom > med_h * 1.6:
            out.append("")
        parts: list[str] = []
        prev: Word | None = None
        for w in sorted(line["words"], key=lambda w: w.x0):
            if prev is not None:
                gap = w.x0 - prev.x1
                parts.append(COLUMN_GAP if gap > char_w * 2.2 else " ")
            parts.append(w.text.strip())
            prev = w
        out.append("".join(parts))
        prev_bottom = line["bottom"]
    return "\n".join(out)
