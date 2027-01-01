"""Turn receipt currency text into an ISO 4217 code.

South African slips print "R", which Intl.NumberFormat rejects.
"""

from __future__ import annotations

DEFAULT_CURRENCY = "ZAR"

_ALIASES = {
    "R": "ZAR",
    "RAND": "ZAR",
    "RANDS": "ZAR",
}


def normalize_currency(value: str | None, *, default: str = DEFAULT_CURRENCY) -> str:
    raw = (value or "").strip().upper()
    if not raw:
        return default
    if raw in _ALIASES:
        return _ALIASES[raw]
    letters = "".join(ch for ch in raw if "A" <= ch <= "Z")
    if letters in _ALIASES:
        return _ALIASES[letters]
    if len(letters) == 3:
        return letters
    return default


def is_zar_code(value: str | None) -> bool:
    """Whether a stored receipt currency counts as South African rand.

    ZAR and the printed aliases R / Rand / Rands count as ZAR, as does the legacy
    NULL or empty currency (older receipts had no OCR currency).
    """
    return normalize_currency(value) == "ZAR"


def format_currency_rejection(value: str | None) -> str:
    """Message used when a non-ZAR receipt cannot be included in ZAR balances."""
    code = normalize_currency(value) if (value or "").strip() else "USD"
    return (
        f"This receipt is in {code}. SplitEasy balances use ZAR. Convert the amounts "
        "to rand and change the currency to ZAR before assigning."
    )


def normalize_currency_strict(value: str) -> str:
    """Normalise explicit user input, rejecting unrecognised non-empty values.

    Used when the user PATCHes a currency themselves: unknown text must not be
    silently turned into ZAR. OCR-derived values keep the lenient fallback.
    """
    raw = (value or "").strip()
    if not raw:
        raise ValueError("Currency cannot be empty")
    normalized = normalize_currency(raw, default="")
    if not normalized:
        raise ValueError(f"Unsupported currency: {raw}")
    return normalized
