"""Split a multi-page document into invoice segments.

A 1,000-page PDF batch typically contains hundreds of invoices of 1-3 pages
each. We detect boundaries page-by-page using cheap signals (no LLM calls):

* "Page 1 of N" starts a new invoice, "Page k of N" (k>1) / "continued" do not,
* a page whose invoice number differs from the current segment's starts one,
* pages without an invoice number (terms, continuation pages) join the current one.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.extraction.normalize import norm_invoice_number
from app.extraction.rules import find_invoice_number
from app.processing.types import PageContent

PAGE_X_OF_Y = re.compile(r"\bpage\s+(\d+)\s*(?:of|/)\s*(\d+)\b", re.I)
CONTINUED = re.compile(r"\b(continued|cont'd|carried\s+forward)\b", re.I)


@dataclass
class Segment:
    index: int
    pages: list[PageContent] = field(default_factory=list)
    invoice_number: str | None = None

    @property
    def page_start(self) -> int:
        return self.pages[0].page_number

    @property
    def page_end(self) -> int:
        return self.pages[-1].page_number

    @property
    def text(self) -> str:
        return "\f".join(p.text for p in self.pages)

    @property
    def ocr_confidence(self) -> float | None:
        confs = [p.ocr_confidence for p in self.pages if p.ocr_confidence is not None]
        return sum(confs) / len(confs) if confs else None


def segment_pages(pages: list[PageContent]) -> list[Segment]:
    usable = [p for p in pages if p.text.strip()]
    if not usable:
        return []
    segments: list[Segment] = []
    current: Segment | None = None
    for page in usable:
        head = page.text[:1500]
        number = find_invoice_number(head)
        pxy = PAGE_X_OF_Y.search(page.text)
        page_idx = int(pxy.group(1)) if pxy else None
        is_continuation = (page_idx is not None and page_idx > 1) or bool(CONTINUED.search(head))

        start_new = False
        if current is None:
            start_new = True
        elif page_idx == 1:
            start_new = True
        elif is_continuation:
            start_new = False
        elif number and current.invoice_number and \
                norm_invoice_number(number) != norm_invoice_number(current.invoice_number):
            start_new = True

        if start_new:
            current = Segment(index=len(segments), invoice_number=number)
            segments.append(current)
        elif number and not current.invoice_number:
            current.invoice_number = number
        current.pages.append(page)
    return segments
