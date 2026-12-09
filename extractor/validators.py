"""
validators.py
-------------
Regex-based validation helpers for year strings, DOIs, and whole records.

All regexes are compiled once at module load as named constants so the
intent is clear and performance is maximised.
"""

from __future__ import annotations

import re
from datetime import datetime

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

# DOI core pattern per CrossRef specification:
#   registrant prefix  : 10. followed by 4–9 digits
#   suffix             : one slash then any printable non-space characters
#                        from the allowed set
_RE_DOI_RAW = re.compile(
    r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)"
)

# Prefixes to strip before extracting the raw DOI token.
_RE_DOI_PREFIX = re.compile(
    r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)",
    re.IGNORECASE,
)

# Trailing punctuation characters that are not part of a valid DOI suffix.
_RE_DOI_TRAILING = re.compile(r"[.,;:\s]+$")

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
    min_year: int = 1900,
    max_year: int | None = None,
) -> bool:
    """Return ``True`` if *year* is a plausible publication year.

    Validation steps:
    1. Must match ``^(19|20)\\d{2}$`` — exactly 4 digits, 19xx or 20xx.
    2. Integer value must be in ``[min_year, max_year]``.

    Args:
        year:     String to validate.
        min_year: Inclusive lower bound (default 1900).
        max_year: Inclusive upper bound (default current calendar year + 1).

    Returns:
        ``True`` if valid, ``False`` otherwise.
    """
    if not year:
        return False
    if not _RE_STRICT_YEAR.match(year):
        return False
    if max_year is None:
        max_year = datetime.now().year + 1
    return min_year <= int(year) <= max_year


def find_doi(text: str | None) -> str | None:
    """Extract and normalise a DOI from *text*.

    Strips common URL prefixes (``https://doi.org/``, ``http://dx.doi.org/``,
    ``doi:``) before searching, then trims trailing punctuation and returns a
    lowercase-normalised DOI string.

    Args:
        text: Raw string that may contain a DOI in any common form.

    Returns:
        Normalised lowercase DOI (e.g. ``"10.1000/abc.123"``), or ``None``.
    """
    if not text:
        return None

    # Strip known URL/prefix wrappers so the core token is exposed.
    cleaned = _RE_DOI_PREFIX.sub("", text.strip())

    match = _RE_DOI_RAW.search(cleaned)
    if not match:
        return None

    doi = match.group(1)
    # Remove any trailing punctuation that leaked into the capture.
    doi = _RE_DOI_TRAILING.sub("", doi)
    return doi.lower()


def is_valid_doi(doi: str | None) -> bool:
    """Return ``True`` if *doi* looks like a structurally valid DOI.

    Args:
        doi: DOI string to test (should already be normalised / lowercase).

    Returns:
        ``True`` if the pattern matches, ``False`` otherwise.
    """
    if not doi:
        return False
    return bool(_RE_DOI_RAW.match(doi))


def validate_record(record: PaperRecord) -> None:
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
    if not record.authors:
        record.issues.append("No authors")

    # --- year ---
    raw_year = record.year
    extracted = extract_year(raw_year)

    if extracted is None:
        record.issues.append("Missing year")
    elif not is_valid_year(extracted):
        record.issues.append(f"Invalid year: '{raw_year}'")

    # --- DOI ---
    normalised_doi = find_doi(record.doi)
    if normalised_doi is not None:
        record.doi = normalised_doi          # normalise in place

    if not record.doi:
        record.issues.append("Missing DOI")
    elif not is_valid_doi(record.doi):
        record.issues.append(f"Malformed DOI: '{record.doi}'")

    # --- keywords ---
    if not record.keywords:
        record.issues.append("No keywords")

    # --- abstract ---
    if not record.abstract or not record.abstract.strip():
        record.issues.append("Missing abstract")
