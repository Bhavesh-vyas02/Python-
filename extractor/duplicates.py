"""
duplicates.py
-------------
Detect duplicate records by normalised title and by normalised DOI.

A duplicate group is two or more records that share the same normalised
title **or** the same normalised DOI.  Within each group, a *conflict*
is noted when:

* Same normalised title but different DOIs.
* Same normalised DOI but different (non-None) normalised titles.

Issue strings are appended to the affected records in-place.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections import defaultdict

from .models import PaperRecord
from .validators import normalize_doi

# ---------------------------------------------------------------------------
# Normalisation helpers
# ---------------------------------------------------------------------------

# Articles to strip from the start of a title.
_LEADING_ARTICLES = re.compile(r"^(the|a|an)\s+")
_MULTI_SPACE = re.compile(r"\s+")


def normalize_title(title: str | None) -> str:
    """Return a canonical form of *title* for duplicate comparison.

    Steps:
    1. NFKD-normalise and remove combining accent marks.
    2. Casefold, then unescape HTML entities.
    3. Replace Unicode punctuation and symbols with spaces.
    4. Collapse whitespace, trim, and drop leading articles.

    Args:
        title: Raw title string.

    Returns:
        Normalised string, or ``""`` if *title* is missing or empty.

    Examples:
        >>> normalize_title("Deep Learning for NLP!")
        'deep learning for nlp'
        >>> normalize_title("DEEP LEARNING FOR NLP!")
        'deep learning for nlp'
        >>> normalize_title("The  Art  of War")
        'art of war'
    """
    if not title or not title.strip():
        return ""

    decomposed = unicodedata.normalize("NFKD", title)
    without_accents = "".join(
        char for char in decomposed
        if not unicodedata.category(char).startswith("M")
    )
    t = html.unescape(without_accents.casefold())
    t = unicodedata.normalize("NFKD", t)
    t = "".join(
        char for char in t
        if not unicodedata.category(char).startswith("M")
    )
    t = "".join(
        " " if unicodedata.category(char)[0] in {"P", "S"} else char
        for char in t
    )
    t = _MULTI_SPACE.sub(" ", t).strip()
    t = _LEADING_ARTICLES.sub("", t).strip()
    return t

def _normalize_doi(doi: str | None) -> str | None:
    """Return a DOI's canonical form for comparison.

    Args:
        doi: DOI string (may already be normalised by validators).

    Returns:
        Lowercase DOI, or ``None``.
    """
    return normalize_doi(doi)


# ---------------------------------------------------------------------------
# Duplicate detection
# ---------------------------------------------------------------------------

DuplicateGroup = dict  # typed alias for readability in return type


def find_duplicates(records: list[PaperRecord]) -> dict[str, list[DuplicateGroup]]:
    """Group records by normalised title and by normalised DOI.

    For each group of 2+ records, a :class:`dict` entry is produced::

        {
            "key":        <normalised title or DOI>,
            "files":      [list of source_file strings],
            "raw_titles": [list of raw title strings],
            "conflict":   True | False,
            "note":       <human-readable conflict description or "">,
        }

    Issue strings (e.g. ``"Duplicate title with paper_3.html"``) are
    appended to each affected record's ``issues`` list in-place.

    Args:
        records: List of :class:`~extractor.models.PaperRecord` objects.

    Returns:
        ``{"by_title": [...], "by_doi": [...]}``
    """
    by_title: dict[str, list[PaperRecord]] = defaultdict(list)
    by_doi: dict[str, list[PaperRecord]] = defaultdict(list)

    for record in records:
        norm_t = record.normalized_title
        if not norm_t and record.title:
            norm_t = normalize_title(record.title)
            record.normalized_title = norm_t
        if norm_t:
            by_title[norm_t].append(record)

        norm_d = _normalize_doi(record.doi)
        if norm_d:
            by_doi[norm_d].append(record)

    title_groups: list[DuplicateGroup] = []
    doi_groups: list[DuplicateGroup] = []

    # --- title duplicates ---
    for norm_title, group in by_title.items():
        if len(group) < 2:
            continue

        files = [r.source_file for r in group]
        raw_titles = [r.title or "" for r in group]

        # Conflict: same title with different DOIs.
        dois = {_normalize_doi(r.doi) for r in group if r.doi}
        conflict = len(dois) > 1
        note = f"Same title but different DOIs: {sorted(dois)}" if conflict else ""

        entry: DuplicateGroup = {
            "key": norm_title,
            "files": files,
            "raw_titles": raw_titles,
            "conflict": conflict,
            "note": note,
        }
        title_groups.append(entry)

        # Annotate each record.
        for record in group:
            other_files = [f for f in files if f != record.source_file]
            for other in other_files:
                issue = f"Duplicate title with {_basename(other)}"
                if issue not in record.issues:
                    record.issues.append(issue)

    # --- DOI duplicates ---
    for norm_doi, group in by_doi.items():
        if len(group) < 2:
            continue

        files = [r.source_file for r in group]
        raw_titles = [r.title or "" for r in group]

        # Conflict: same DOI with different non-None titles.
        norm_titles = {
            r.normalized_title or normalize_title(r.title)
            for r in group if r.title
        }
        conflict = len(norm_titles) > 1
        note = (
            f"Same DOI but different titles: {sorted(norm_titles)}"
            if conflict
            else ""
        )

        entry = {
            "key": norm_doi,
            "files": files,
            "raw_titles": raw_titles,
            "conflict": conflict,
            "note": note,
        }
        doi_groups.append(entry)

        # Annotate each record.
        for record in group:
            other_files = [f for f in files if f != record.source_file]
            for other in other_files:
                issue = f"Duplicate DOI with {_basename(other)}"
                if issue not in record.issues:
                    record.issues.append(issue)

    return {"by_title": title_groups, "by_doi": doi_groups}


def _basename(path: str) -> str:
    """Return the last component of a path (after the last ``/`` or ``\\``).

    Args:
        path: File path string, potentially containing ``#index`` suffix.

    Returns:
        Filename component only.
    """
    # Handle both separators and strip any #index suffix for readability.
    name = path.replace("\\", "/").split("/")[-1]
    return name
