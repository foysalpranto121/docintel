"""LLM-based extraction with schema-constrained (tool / JSON-schema) output.

Providers:
* anthropic — Claude via the Messages API with a forced tool call
* openai    — any OpenAI-compatible Chat Completions endpoint with json_schema
              response format (OpenAI, Azure OpenAI, vLLM, Ollama, ...)

The LLM never writes to the database directly: its output is parsed into the
same `InvoiceData` model and then passed through `grounding.ground()` which
drops any value that cannot be found in the source text.
"""
from __future__ import annotations

import json
import logging
import random
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from app.config import Settings
from app.extraction.normalize import clean_name, normalize_currency, parse_amount, parse_date
from app.extraction.schema import INVOICE_FIELDS, InvoiceData, LineItemData

log = logging.getLogger(__name__)

SYSTEM_PROMPT = (Path(__file__).parent / "prompts" / "invoice_extraction_system.md").read_text()
PROMPT_VERSION = "invoice-extraction-v3"

_nullable_str = {"type": ["string", "null"]}
INVOICE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "invoice_number": _nullable_str,
        "invoice_date": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
        "supplier_name": _nullable_str,
        "customer_name": _nullable_str,
        "subtotal": {"type": ["string", "null"], "description": "decimal string e.g. 1234.50"},
        "tax": {"type": ["string", "null"]},
        "total": {"type": ["string", "null"]},
        "currency": {"type": ["string", "null"], "description": "ISO-4217 code"},
        "line_items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "description": _nullable_str,
                    "quantity": _nullable_str,
                    "unit_price": _nullable_str,
                    "amount": _nullable_str,
                },
                "required": ["description", "quantity", "unit_price", "amount"],
                "additionalProperties": False,
            },
        },
        "confidence": {
            "type": "object",
            "properties": {f: {"type": "number"} for f in INVOICE_FIELDS + ["line_items"]},
            "required": INVOICE_FIELDS + ["line_items"],
            "additionalProperties": False,
        },
        "evidence": {
            "type": "object",
            "properties": {f: _nullable_str for f in INVOICE_FIELDS},
            "required": INVOICE_FIELDS,
            "additionalProperties": False,
        },
    },
    "required": INVOICE_FIELDS + ["line_items", "confidence", "evidence"],
    "additionalProperties": False,
}


class LLMError(Exception):
    pass


class LLMUnavailableError(LLMError):
    pass


def prepare_document_text(text: str, max_chars: int) -> str:
    """Truncate long text keeping head (header fields) and tail (totals); neutralise tag breakouts."""
    text = text.replace("</document>", "</ document>").replace("<document>", "< document>")
    if len(text) <= max_chars:
        return text
    head = int(max_chars * 0.7)
    tail = max_chars - head
    omitted = len(text) - head - tail
    return f"{text[:head]}\n[... {omitted} characters omitted ...]\n{text[-tail:]}"


class _Semaphore:
    """Process-wide cap on concurrent LLM calls (protects rate limits)."""

    _lock = threading.Lock()
    _sem: threading.BoundedSemaphore | None = None

    @classmethod
    def get(cls, n: int) -> threading.BoundedSemaphore:
        with cls._lock:
            if cls._sem is None:
                cls._sem = threading.BoundedSemaphore(max(1, n))
            return cls._sem


class LLMExtractor:
    def __init__(self, settings: Settings, client: Any | None = None, http: httpx.Client | None = None):
        self.settings = settings
        self._client = client
        self._http = http

    # ------------------------------------------------------------------ providers
    def _anthropic_call(self, doc_text: str) -> dict[str, Any]:
        if self._client is None:
            if not self.settings.anthropic_api_key:
                raise LLMUnavailableError("ANTHROPIC_API_KEY not configured")
            import anthropic

            self._client = anthropic.Anthropic(
                api_key=self.settings.anthropic_api_key, timeout=self.settings.llm_timeout_s, max_retries=0
            )
        resp = self._client.messages.create(
            model=self.settings.llm_model,
            max_tokens=4096,
            temperature=0,
            system=SYSTEM_PROMPT,
            tools=[{
                "name": "record_invoice",
                "description": "Record the structured invoice fields extracted from the document.",
                "input_schema": INVOICE_JSON_SCHEMA,
            }],
            tool_choice={"type": "tool", "name": "record_invoice"},
            messages=[{"role": "user", "content": f"<document>\n{doc_text}\n</document>"}],
        )
        for block in resp.content:
            if getattr(block, "type", None) == "tool_use":
                return dict(block.input)
        raise LLMError("model did not return a tool call")

    def _openai_call(self, doc_text: str) -> dict[str, Any]:
        if not self.settings.openai_api_key:
            raise LLMUnavailableError("OPENAI_API_KEY not configured")
        http = self._http or httpx.Client(timeout=self.settings.llm_timeout_s)
        r = http.post(
            f"{self.settings.openai_base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {self.settings.openai_api_key}"},
            json={
                "model": self.settings.llm_model,
                "temperature": 0,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": f"<document>\n{doc_text}\n</document>"},
                ],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "record_invoice", "schema": INVOICE_JSON_SCHEMA, "strict": True},
                },
            },
        )
        if r.status_code == 429 or r.status_code >= 500:
            raise _Transient(f"HTTP {r.status_code}")
        r.raise_for_status()
        return json.loads(r.json()["choices"][0]["message"]["content"])

    # ------------------------------------------------------------------ public
    def extract(self, text: str) -> InvoiceData:
        doc_text = prepare_document_text(text, self.settings.llm_max_chars)
        call = self._anthropic_call if self.settings.llm_provider == "anthropic" else self._openai_call
        sem = _Semaphore.get(self.settings.llm_max_concurrency)
        last_exc: Exception | None = None
        for attempt in range(self.settings.llm_max_retries + 1):
            try:
                with sem:
                    started = time.perf_counter()
                    payload = call(doc_text)
                    log.info("llm extraction ok", extra={"latency_ms": int((time.perf_counter() - started) * 1000)})
                return parse_llm_payload(payload, self.settings.date_day_first)
            except LLMUnavailableError:
                raise
            except Exception as exc:  # transient network / rate-limit / malformed output
                last_exc = exc
                if not _is_retryable(exc) or attempt == self.settings.llm_max_retries:
                    break
                time.sleep(min(20.0, (2 ** attempt) + random.random()))
        raise LLMError(f"LLM extraction failed: {last_exc}")


class _Transient(Exception):
    pass


def _is_retryable(exc: Exception) -> bool:
    if isinstance(exc, (_Transient, httpx.TimeoutException, httpx.TransportError)):
        return True
    name = type(exc).__name__
    return name in {"RateLimitError", "APIConnectionError", "APITimeoutError", "InternalServerError",
                    "OverloadedError", "ServiceUnavailableError"}


def parse_llm_payload(payload: dict[str, Any], day_first: bool = True) -> InvoiceData:
    """Convert raw tool/JSON output into InvoiceData with strict type normalisation."""
    inv = InvoiceData(method="llm", raw={"prompt_version": PROMPT_VERSION, "payload": payload})
    conf = payload.get("confidence") or {}
    evidence = payload.get("evidence") or {}

    def c(field: str) -> float:
        try:
            return float(conf.get(field, 0.5))
        except (TypeError, ValueError):
            return 0.5

    if payload.get("invoice_number"):
        inv.set("invoice_number", str(payload["invoice_number"]).strip(), c("invoice_number"),
                evidence.get("invoice_number"))
    d = parse_date(payload.get("invoice_date"), day_first)
    if d:
        inv.set("invoice_date", d, c("invoice_date"), evidence.get("invoice_date"))
    for f in ("supplier_name", "customer_name"):
        name = clean_name(payload.get(f))
        if name:
            inv.set(f, name, c(f), evidence.get(f))
    for f in ("subtotal", "tax", "total"):
        amt = parse_amount(payload.get(f))
        if amt is not None:
            inv.set(f, amt.quantize(amt.__class__("0.01")), c(f), evidence.get(f))
    cur = normalize_currency(payload.get("currency"))
    if cur:
        inv.set("currency", cur, c("currency"), evidence.get("currency"))
    items = []
    for row in payload.get("line_items") or []:
        if not isinstance(row, dict):
            continue
        item = LineItemData(
            description=clean_name(row.get("description")),
            quantity=parse_amount(row.get("quantity")),
            unit_price=parse_amount(row.get("unit_price")),
            amount=parse_amount(row.get("amount")),
        )
        if item.amount is not None:
            item.amount = item.amount.quantize(item.amount.__class__("0.01"))
        if any(v is not None for v in item.model_dump().values()):
            items.append(item)
    if items:
        inv.line_items = items
        inv.field_confidence["line_items"] = round(c("line_items"), 3)
    return inv
