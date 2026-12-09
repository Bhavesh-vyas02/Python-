"""
validators.py
-------------
Regex-based validation helpers for year strings, DOIs, and whole records.

All regexes are compiled once at module load as named constants so the
intent is clear and performance is maximised.
"""

from __future__ import annotations

import re
from urllib.parse import unquote

from .config import Config, DEFAULT_MAX_YEAR, DEFAULT_MIN_YEAR
from .models import PaperRecord

# ---------------------------------------------------------------------------
# Module-level compiled regex constants
# ---------------------------------------------------------------------------

# Finds the first four-consecutive-digit group that could be a year.
# Anchored with word boundaries to avoid matching digits inside longer
# numbers (e.g. "20211" should not yield "2021" — handled in extract_year).
_RE_FOUR_DIGITS = re.compile(r"\b(\d{4})\b")

# Strict year format: exactly four digits starting with 19 or 20.
# Rejects "21", "20211", "abcd", "1850", "2099", etc. (range check is
# done separately to allow the caller to control min/max).
_RE_STRICT_YEAR = re.compile(r"^(19|20)\d{2}$")
_RE_GENERIC_YEAR = re.compile(r"^\d{4}$")

# DOI format: registrant prefix followed by a slash and a non-space suffix.
_RE_DOI_VALID = re.compile(r"^10\.\d{4,9}/\S+$")
_RE_DOI_RAW = re.compile(r"\b(10\.\d{4,9}/[^\s<>\"']+)", re.IGNORECASE)
_RE_DOI_PREFIX = re.compile(
    r"^(?:https?://(?:dx\.)?doi\.org/|doi\.org/|doi:\s*|doi\s+)",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------


def extract_year(raw: str | None) -> str | None:
    """Extract the first plausible 4-digit year token from *raw*.

    Handles formats such as:
    * ``"2021"``
    * ``"March 12, 2021"``
    * ``"2021/03/12"``
    * ``"2021-03"``

    Uses word-boundary matching so ``"20211"`` does **not** yield ``"2021"``.

    Args:
        raw: Arbitrary string that may contain a year.

    Returns:
        The first 4-digit word token found, or ``None``.
    """
    if not raw:
        return None
    match = _RE_FOUR_DIGITS.search(raw)
    return match.group(1) if match else None


def is_valid_year(
    year: str | None,
    min_year: int | Config | None = None,
    max_year: int | None = None,
    config: Config | None = None,
) -> bool:
    """Return ``True`` if *year* is a plausible publication year.

    The default range accepts exactly four digits in ``[1900, current year + 1]``.
    A range outside 1900–2099 uses a generic four-digit format check.

    Args:
        year:     String to validate.
        min_year: Optional inclusive lower bound for compatibility.
        max_year: Optional inclusive upper bound for compatibility.
        config: Shared run configuration; takes precedence over separate bounds.

    Returns:
        ``True`` if valid, ``False`` otherwise.
    """
    if not year:
        return False
    if isinstance(min_year, Config):
        if config is not None:
            raise ValueError("pass a Config either positionally or by keyword, not both")
        config = min_year
        min_year = None
    if config is None:
        config = Config(
            min_year=DEFAULT_MIN_YEAR if min_year is None else min_year,
            max_year=DEFAULT_MAX_YEAR if max_year is None else max_year,
        )
    # Configured ranges outside 1900–2099 must still accept their four-digit years.
    year_pattern = (
        _RE_STRICT_YEAR
        if config.min_year >= 1900 and config.max_year <= 2099
        else _RE_GENERIC_YEAR
    )
    if not year_pattern.match(year):
        return False
    return config.min_year <= int(year) <= config.max_year


def normalize_doi(doi: str | None) -> str | None:
    """Clean and validate a DOI string.

    Strips surrounding wrappers and supported URL/DOI prefixes, URL-decodes,
    trims citation punctuation, lowercases, and checks the DOI format.

    Args:
        doi: Raw DOI string in a supported form.

    Returns:
        Normalised lowercase DOI (e.g. ``"10.1000/abc.123"``), or ``None``.
    """
    if not doi or not doi.strip():
        return None

    cleaned = doi.strip().strip("<>\"'[](){}").strip()
    cleaned = _RE_DOI_PREFIX.sub("", cleaned, count=1)
    cleaned = unquote(cleaned).strip().strip("<>\"'[](){}").strip()
    cleaned = cleaned.rstrip(".,;)]\"").strip()
    cleaned = cleaned.lower()
    return cleaned if _RE_DOI_VALID.fullmatch(cleaned) else None


def find_doi(text: str | None) -> str | None:
    """Extract a DOI from a bare value or surrounding citation text.

    Args:
        text: Text containing a DOI in any supported form.

    Returns:
        Normalised lowercase DOI, or ``None`` when no valid DOI is found.
    """
    direct = normalize_doi(text)
    if direct:
        return direct
    if not text:
        return None
    match = _RE_DOI_RAW.search(text)
    return normalize_doi(match.group(1)) if match else None


def is_valid_doi(doi: str | None) -> bool:
    """Return ``True`` if *doi* normalizes to a valid DOI.

    Args:
        doi: DOI string in a supported form.

    Returns:
        ``True`` if the pattern matches, ``False`` otherwise.
    """
    return normalize_doi(doi) is not None


def validate_record(record: PaperRecord, config: Config | None = None) -> None:
    """Append human-readable issue strings to *record.issues* in-place.

    Checks performed (in order):
    * Missing title
    * No authors
    * Missing year
    * Invalid year (regex + range)
    * Missing DOI
    * Malformed DOI
    * No keywords
    * Missing abstract

    Also normalises ``record.doi`` by running it through :func:`find_doi`
    so downstream code always works with clean lowercase DOIs.

    Args:
        record: :class:`~extractor.models.PaperRecord` to validate.
    """
    # --- title ---
    if not record.title or not record.title.strip():
        record.issues.append("Missing title")

    # --- authors ---
    if not any(author.strip() for author in record.authors):
        record.issues.append("No authors")

    # --- year ---
    raw_year = record.year
    extracted = extract_year(raw_year)

    if extracted is None:
        record.issues.append("Missing year")
    elif not is_valid_year(extracted, config=config):
        settings = config or Config()
        record.issues.append(
            f"Invalid year: '{raw_year}' "
            f"(allowed {settings.min_year}-{settings.max_year})"
        )

    # --- DOI ---
    raw_doi = record.raw_doi if record.raw_doi is not None else record.doi
    record.raw_doi = raw_doi
    normalised_doi = find_doi(raw_doi)
    record.doi = normalised_doi

    if not raw_doi or not raw_doi.strip():
        record.issues.append("Missing DOI")
    elif normalised_doi is None:
        record.issues.append(f"Malformed DOI: '{raw_doi}'")

    # --- keywords ---
    if not record.keywords:
        record.issues.append("No keywords")

    # --- abstract ---
    if not record.abstract or not record.abstract.strip():
        record.issues.append("Missing abstract")
