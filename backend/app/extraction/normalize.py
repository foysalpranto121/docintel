"""Normalisation helpers: amounts, dates, currencies, names."""
from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal, InvalidOperation

CURRENCY_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "₹": "INR", "৳": "BDT", "₩": "KRW",
                    "₺": "TRY", "₽": "RUB", "₱": "PHP", "₦": "NGN", "฿": "THB"}
# Common codes used for *detection* in free text (excludes codes that are also
# frequent English words such as ALL, TOP, CUP).
COMMON_CURRENCIES = {
    "USD", "EUR", "GBP", "JPY", "CNY", "INR", "BDT", "AUD", "CAD", "CHF", "SGD", "HKD", "NZD", "SEK", "NOK",
    "DKK", "ZAR", "AED", "SAR", "QAR", "KWD", "MYR", "THB", "IDR", "PHP", "PKR", "LKR", "NPR", "KRW", "BRL",
    "MXN", "TRY", "RUB", "PLN", "CZK", "HUF", "ILS", "EGP", "NGN", "KES", "OMR", "BHD", "VND",
}
# Full ISO-4217 active list used for *validation*.
ISO_4217 = COMMON_CURRENCIES | {
    "AFN", "ALL", "AMD", "ANG", "AOA", "ARS", "AWG", "AZN", "BAM", "BBD", "BGN", "BIF", "BMD", "BND", "BOB",
    "BSD", "BTN", "BWP", "BYN", "BZD", "CDF", "CLP", "COP", "CRC", "CUP", "CVE", "DJF", "DOP", "DZD", "ERN",
    "ETB", "FJD", "FKP", "GEL", "GHS", "GIP", "GMD", "GNF", "GTQ", "GYD", "HNL", "HTG", "IQD", "IRR", "ISK",
    "JMD", "JOD", "KGS", "KHR", "KMF", "KPW", "KYD", "KZT", "LAK", "LBP", "LRD", "LSL", "LYD", "MAD", "MDL",
    "MGA", "MKD", "MMK", "MNT", "MOP", "MRU", "MUR", "MVR", "MWK", "MZN", "NAD", "NIO", "PAB", "PEN", "PGK",
    "PYG", "RON", "RSD", "RWF", "SBD", "SCR", "SDG", "SHP", "SLE", "SOS", "SRD", "SSP", "STN", "SYP", "SZL",
    "TJS", "TMT", "TND", "TOP", "TTD", "TWD", "TZS", "UAH", "UGX", "UYU", "UZS", "VES", "VUV", "WST", "XAF",
    "XCD", "XOF", "XPF", "YER", "ZMW", "ZWL",
}

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
MONTHS.update({"sept": 9, "january": 1, "february": 2, "march": 3, "april": 4, "june": 6, "july": 7,
               "august": 8, "september": 9, "october": 10, "november": 11, "december": 12})

# A money-like number token: optional sign/paren, optional currency, digits with
# optional thousands groups and 1-2 decimals. Excludes dates (12/03/2025),
# percentages (15%), identifiers (INV-2025, X200) and decimals glued to words.
MONEY_TOKEN = re.compile(
    r"(?<![\w.,/-])"
    r"(\(?-?\s?(?:[$€£¥₹৳]\s?)?"
    r"(?:\d{1,3}(?:[,.']\d{3})+|\d+)"
    r"(?:[.,]\d{1,2})?\)?)"
    r"(?![\w%/-]|[.,]\d)"
)


def parse_amount(value: object) -> Decimal | None:
    """Parse '1,234.56', '1.234,56', '(99.00)', '$ 12', 'USD 1 234.00' -> Decimal."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and value != value:  # NaN
            return None
        return Decimal(str(round(value, 6))).normalize() if isinstance(value, float) else Decimal(value)
    s = str(value).strip()
    if not s:
        return None
    negative = s.startswith("(") and s.endswith(")") or s.startswith("-") or s.startswith("−") or s.endswith("-")
    s = re.sub(r"[A-Za-z]{3}(?=\s|\d|$)", "", s) if re.search(r"\d", s) else s
    for sym in CURRENCY_SYMBOLS:
        s = s.replace(sym, "")
    s = s.replace("(", "").replace(")", "").replace("−", "").replace("-", "").replace("'", "").replace(" ", "")
    s = s.replace(" ", "")
    # OCR confusions inside an otherwise numeric token
    if re.fullmatch(r"[\dOolI.,]+", s) and re.search(r"\d", s):
        s = s.replace("O", "0").replace("o", "0").replace("l", "1").replace("I", "1")
    if not re.fullmatch(r"\d[\d.,]*", s):
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):  # 1.234,56
            s = s.replace(".", "").replace(",", ".")
        else:  # 1,234.56
            s = s.replace(",", "")
    elif "," in s:
        if re.fullmatch(r"\d{1,3}(,\d{3})+,\d{2}", s):  # OCR: '3,135,57' -> 3135.57
            s = s[: s.rfind(",")].replace(",", "") + "." + s[-2:]
        elif re.fullmatch(r"\d{1,3}(,\d{3})+", s):
            s = s.replace(",", "")
        elif re.fullmatch(r"\d+,\d{1,2}", s):
            s = s.replace(",", ".")
        else:
            s = s.replace(",", "")
    elif s.count(".") > 1:
        s = s.replace(".", "")  # 1.234.567 thousands
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return -d if negative else d


def find_amounts(line: str) -> list[tuple[Decimal, str]]:
    out = []
    for m in MONEY_TOKEN.finditer(line):
        raw = m.group(1)
        val = parse_amount(raw)
        if val is not None:
            out.append((val, raw))
    return out


def money(d: Decimal | None) -> Decimal | None:
    return None if d is None else d.quantize(Decimal("0.01"))


# ----------------------------------------------------------------------------- dates
_DATE_RES = [
    (re.compile(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b"), "ymd"),
    (re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})\b"), "xxy"),
    (re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s\-.]+([A-Za-z]{3,9})\.?,?[\s\-.]+(\d{4})\b"), "dmy_text"),
    (re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b"), "mdy_text"),
]


def _mk(y: int, m: int, d: int) -> dt.date | None:
    if y < 100:
        y += 2000 if y < 70 else 1900
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def find_dates(text: str, day_first: bool = True) -> list[tuple[dt.date, str, bool]]:
    """Return (date, raw, ambiguous) tuples in order of appearance."""
    found: list[tuple[int, dt.date, str, bool]] = []
    for rx, kind in _DATE_RES:
        for m in rx.finditer(text):
            g = m.groups()
            amb = False
            d: dt.date | None = None
            if kind == "ymd":
                d = _mk(int(g[0]), int(g[1]), int(g[2]))
            elif kind == "xxy":
                a, b, y = int(g[0]), int(g[1]), int(g[2])
                if a > 12 >= b:
                    d = _mk(y, b, a)
                elif b > 12 >= a:
                    d = _mk(y, a, b)
                else:
                    amb = a != b
                    d = _mk(y, b, a) if day_first else _mk(y, a, b)
            elif kind == "dmy_text":
                mon = MONTHS.get(g[1].lower())
                d = _mk(int(g[2]), mon, int(g[0])) if mon else None
            else:
                mon = MONTHS.get(g[0].lower())
                d = _mk(int(g[2]), mon, int(g[1])) if mon else None
            if d:
                found.append((m.start(), d, m.group(0), amb))
    found.sort(key=lambda t: t[0])
    # drop overlapping matches (keep first)
    result, last_end = [], -1
    for start, d, raw, amb in found:
        if start < last_end:
            continue
        result.append((d, raw, amb))
        last_end = start + len(raw)
    return result


def parse_date(value: object, day_first: bool = True) -> dt.date | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, (int, float)) and 20000 < float(value) < 80000:  # Excel serial date
        return dt.date(1899, 12, 30) + dt.timedelta(days=int(value))
    s = str(value).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[T ].*)?", s):
        return _mk(int(s[:4]), int(s[5:7]), int(s[8:10]))
    if re.fullmatch(r"\d{5}(?:\.0+)?", s) and 20000 < float(s) < 80000:
        return dt.date(1899, 12, 30) + dt.timedelta(days=int(float(s)))
    dates = find_dates(s, day_first)
    return dates[0][0] if dates else None


# ----------------------------------------------------------------------------- currency
def normalize_currency(value: object) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    up = s.upper()
    if up in ISO_4217:
        return up
    if s in CURRENCY_SYMBOLS:
        return CURRENCY_SYMBOLS[s]
    if up in {"TK", "TAKA"}:
        return "BDT"
    m = re.search(r"\b([A-Z]{3})\b", up)
    if m and m.group(1) in ISO_4217:
        return m.group(1)
    for sym, code in CURRENCY_SYMBOLS.items():
        if sym in s:
            return code
    return None


def detect_currency(text: str) -> tuple[str | None, float, str | None]:
    """Return (ISO code, confidence, evidence) from free text."""
    m = re.search(r"currency\s*[:\-]?\s*([A-Z0-9]{3})\b", text, re.I)
    if m:
        code = m.group(1).upper()
        if code in ISO_4217:
            return code, 0.95, m.group(0)
        # OCR slip (e.g. 'BOT' for 'BDT'): accept a unique common code one edit away
        close = [c for c in COMMON_CURRENCIES if sum(a != b for a, b in zip(c, code)) == 1]
        if len(close) == 1:
            return close[0], 0.55, m.group(0)
    counts: dict[str, int] = {}
    for code in re.findall(r"\b([A-Z]{3})\b", text):
        if code in COMMON_CURRENCIES:
            counts[code] = counts.get(code, 0) + 1
    if counts:
        code = max(counts, key=counts.get)
        return code, 0.85 if counts[code] > 1 else 0.75, code
    sym_counts: dict[str, int] = {}
    for sym, code in CURRENCY_SYMBOLS.items():
        n = text.count(sym)
        if n:
            sym_counts[code] = sym_counts.get(code, 0) + n
    if re.search(r"\bTk\.?\s?\d", text):
        sym_counts["BDT"] = sym_counts.get("BDT", 0) + 1
    if sym_counts:
        code = max(sym_counts, key=sym_counts.get)
        conf = 0.6 if code == "USD" else 0.75  # "$" is shared by many currencies
        return code, conf, code
    return None, 0.0, None


# ----------------------------------------------------------------------------- names
def clean_name(value: str | None) -> str | None:
    if value is None:
        return None
    s = re.sub(r"\s+", " ", str(value)).strip(" \t:;,-|")
    return s or None


def norm_key(value: str | None) -> str:
    """Aggressive normalisation used for matching/duplicate detection."""
    if not value:
        return ""
    s = value.lower()
    s = re.sub(r"\b(ltd|limited|llc|inc|incorporated|corp|corporation|co|company|plc|gmbh|pvt|private)\b\.?", "", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def norm_invoice_number(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"[^A-Z0-9]", "", value.upper()).replace("O", "0")
