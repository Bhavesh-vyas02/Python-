"""
reports.py
----------
Generate human-readable and machine-readable reports from processed records.

Public functions
~~~~~~~~~~~~~~~~
* :func:`author_summary`    – per-author paper counts, years, titles.
* :func:`year_summary`      – counts per valid year + unknown/invalid bucket.
* :func:`incomplete_report` – records that have at least one issue.
* :func:`print_console_report` – aligned columns, clear section headers.
* :func:`export_csv`        – write records to a CSV file.
* :func:`export_json`       – write an arbitrary report dict to JSON.
"""

from __future__ import annotations

import csv
import json
import logging
import os
from collections import defaultdict
from typing import Any

from .models import PaperRecord
from .validators import extract_year, is_valid_year

logger = logging.getLogger(__name__)

# Total number of fields that can be "complete" (title, authors, year, doi,
# keywords, abstract).
_TOTAL_FIELDS = 6


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _field_score(record: PaperRecord) -> int:
    """Count how many of the 6 core fields are present and non-empty.

    Args:
        record: A validated :class:`~extractor.models.PaperRecord`.

    Returns:
        Integer in ``[0, 6]``.
    """
    score = 0
    if record.title and record.title.strip():
        score += 1
    if record.authors:
        score += 1
    year = extract_year(record.year)
    if year and is_valid_year(year):
        score += 1
    if record.doi:
        score += 1
    if record.keywords:
        score += 1
    if record.abstract and record.abstract.strip():
        score += 1
    return score


def _completeness_pct(record: PaperRecord) -> float:
    """Return completeness as a percentage (0–100).

    Args:
        record: A validated :class:`~extractor.models.PaperRecord`.

    Returns:
        Float percentage rounded to one decimal place.
    """
    return round(_field_score(record) / _TOTAL_FIELDS * 100, 1)


def _norm_author(author: str) -> str:
    """Lowercase and strip whitespace from an author name.

    Args:
        author: Raw author name string.

    Returns:
        Normalised string.
    """
    return author.strip().lower()


# ---------------------------------------------------------------------------
# Public report builders
# ---------------------------------------------------------------------------


def author_summary(records: list[PaperRecord]) -> dict[str, dict]:
    """Build a per-author summary across all records.

    Each author entry contains:
    * ``"paper_count"`` – integer.
    * ``"years"``       – sorted list of valid year strings.
    * ``"titles"``      – list of raw title strings.

    Multi-author papers count toward **each** author.

    Args:
        records: Processed and validated records.

    Returns:
        ``{normalised_author_name: {"paper_count": int, "years": [...], "titles": [...]}}``.
    """
    summary: dict[str, dict] = {}

    for record in records:
        year = extract_year(record.year)
        valid_year = year if (year and is_valid_year(year)) else None
        title = record.title or "(untitled)"

        for author in record.authors:
            key = _norm_author(author)
            if key not in summary:
                summary[key] = {
                    "display_name": author.strip(),
                    "paper_count": 0,
                    "years": [],
                    "titles": [],
                }
            entry = summary[key]
            entry["paper_count"] += 1
            entry["titles"].append(title)
            if valid_year and valid_year not in entry["years"]:
                entry["years"].append(valid_year)

    # Sort years for each author.
    for entry in summary.values():
        entry["years"].sort()

    return summary


def year_summary(records: list[PaperRecord]) -> dict[str, int]:
    """Count records per valid publication year (ascending), plus unknowns.

    Args:
        records: Processed and validated records.

    Returns:
        ``{year_string: count}`` with an ``"Unknown/Invalid"`` key for
        records whose year is absent or invalid.  The dict is sorted
        with valid years first (ascending) and ``"Unknown/Invalid"`` last.
    """
    counts: dict[str, int] = defaultdict(int)

    for record in records:
        year = extract_year(record.year)
        if year and is_valid_year(year):
            counts[year] += 1
        else:
            counts["Unknown/Invalid"] += 1

    # Sort: valid years ascending, unknown last.
    sorted_counts: dict[str, int] = {}
    for key in sorted(k for k in counts if k != "Unknown/Invalid"):
        sorted_counts[key] = counts[key]
    if "Unknown/Invalid" in counts:
        sorted_counts["Unknown/Invalid"] = counts["Unknown/Invalid"]

    return sorted_counts


def incomplete_report(records: list[PaperRecord]) -> list[dict]:
    """Return details for every record that has at least one issue.

    Each entry contains:
    * ``"source_file"``       – file identifier.
    * ``"title"``             – raw title or ``"(none)"``.
    * ``"missing_fields"``    – issues that begin with "Missing" or "No ".
    * ``"issues"``            – full list of issues.
    * ``"completeness_pct"``  – float percentage of fields present and valid.

    Args:
        records: Processed and validated records.

    Returns:
        List of dicts, one per incomplete record.
    """
    result: list[dict] = []
    for record in records:
        if not record.issues:
            continue
        missing = [i for i in record.issues if i.startswith(("Missing", "No "))]
        result.append(
            {
                "source_file": record.source_file,
                "title": record.title or "(none)",
                "missing_fields": missing,
                "issues": list(record.issues),
                "completeness_pct": _completeness_pct(record),
            }
        )
    return result


# ---------------------------------------------------------------------------
# Console printer
# ---------------------------------------------------------------------------

_SEP = "=" * 70
_THIN = "-" * 70


def _header(text: str) -> str:
    return f"\n{_SEP}\n  {text}\n{_SEP}"


def print_console_report(
    records: list[PaperRecord],
    duplicates: dict[str, list],
    out_folder: str | None = None,
) -> None:
    """Print a formatted report to stdout.

    Sections printed:
    1. Summary Stats
    2. Author-wise breakdown
    3. Year-wise breakdown
    4. Incomplete Records
    5. Duplicate Groups

    Args:
        records:    Processed and validated records.
        duplicates: Output of :func:`~extractor.duplicates.find_duplicates`.
        out_folder: If provided, printed at the top as the output directory.
    """
    total = len(records)
    incomplete = [r for r in records if r.issues]
    complete = total - len(incomplete)

    all_dup_groups = (
        len(duplicates.get("by_title", []))
        + len(duplicates.get("by_doi", []))
    )

    # ------------------------------------------------------------------ #
    print(_header("SUMMARY STATS"))
    print(f"  {'Total records':<30} {total}")
    print(f"  {'Complete records':<30} {complete}")
    print(f"  {'Incomplete records':<30} {len(incomplete)}")
    print(f"  {'Duplicate groups':<30} {all_dup_groups}")
    if out_folder:
        print(f"  {'Output folder':<30} {out_folder}")

    # ------------------------------------------------------------------ #
    print(_header("AUTHOR-WISE BREAKDOWN"))
    a_summary = author_summary(records)
    if not a_summary:
        print("  (no authors found)")
    else:
        # Sort by paper count descending, then author name.
        for auth_key in sorted(
            a_summary, key=lambda k: (-a_summary[k]["paper_count"], k)
        ):
            entry = a_summary[auth_key]
            years_str = ", ".join(entry["years"]) or "—"
            print(f"\n  {entry['display_name']}")
            print(f"    Papers : {entry['paper_count']}")
            print(f"    Years  : {years_str}")
            for t in entry["titles"]:
                print(f"    • {t}")

    # ------------------------------------------------------------------ #
    print(_header("YEAR-WISE BREAKDOWN"))
    y_summary = year_summary(records)
    if not y_summary:
        print("  (no year data)")
    else:
        col_w = max(len(k) for k in y_summary) + 2
        for year_key, count in y_summary.items():
            bar = "█" * count
            print(f"  {year_key:<{col_w}} {count:>4}  {bar}")

    # ------------------------------------------------------------------ #
    print(_header("INCOMPLETE RECORDS"))
    inc_report = incomplete_report(records)
    if not inc_report:
        print("  All records are complete. ✓")
    else:
        for entry in inc_report:
            fname = os.path.basename(entry["source_file"])
            print(f"\n  {fname}  [{entry['completeness_pct']}% complete]")
            print(f"    Title : {entry['title'][:70]}")
            for issue in entry["issues"]:
                print(f"    ✗ {issue}")

    # ------------------------------------------------------------------ #
    print(_header("DUPLICATE GROUPS"))
    has_dups = False

    title_groups = duplicates.get("by_title", [])
    doi_groups = duplicates.get("by_doi", [])

    if title_groups:
        has_dups = True
        print("\n  By Title:")
        for grp in title_groups:
            print(f"\n    Key   : {grp['key']}")
            print(f"    Files : {', '.join(os.path.basename(f) for f in grp['files'])}")
            if grp["conflict"]:
                print(f"    ⚠ CONFLICT: {grp['note']}")

    if doi_groups:
        has_dups = True
        print("\n  By DOI:")
        for grp in doi_groups:
            print(f"\n    Key   : {grp['key']}")
            print(f"    Files : {', '.join(os.path.basename(f) for f in grp['files'])}")
            titles_str = " | ".join(t for t in grp["raw_titles"] if t)
            print(f"    Titles: {titles_str[:80]}")
            if grp["conflict"]:
                print(f"    ⚠ CONFLICT: {grp['note']}")

    if not has_dups:
        print("  No duplicates found.")

    print(f"\n{_SEP}\n")


# ---------------------------------------------------------------------------
# Export functions
# ---------------------------------------------------------------------------


def export_csv(records: list[PaperRecord], path: str) -> None:
    """Write all records to a CSV file at *path*.

    Columns: source_file, title, authors, year, doi, keywords, abstract,
    completeness_pct, issues.

    List fields (authors, keywords, issues) are joined with ``" | "``.

    Args:
        records: Records to export.
        path:    Destination file path.
    """
    fieldnames = [
        "source_file",
        "title",
        "authors",
        "year",
        "doi",
        "keywords",
        "abstract",
        "completeness_pct",
        "issues",
    ]

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)

    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for r in records:
            writer.writerow(
                {
                    "source_file": r.source_file,
                    "title": r.title or "",
                    "authors": " | ".join(r.authors),
                    "year": r.year or "",
                    "doi": r.doi or "",
                    "keywords": " | ".join(r.keywords),
                    "abstract": (r.abstract or "")[:300],
                    "completeness_pct": _completeness_pct(r),
                    "issues": " | ".join(r.issues),
                }
            )
    logger.info("CSV exported to %s", path)


def export_json(report_dict: dict[str, Any], path: str) -> None:
    """Serialise *report_dict* to a pretty-printed JSON file at *path*.

    Args:
        report_dict: Arbitrary dict (must be JSON-serialisable).
        path:        Destination file path.
    """
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)

    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report_dict, fh, indent=2, ensure_ascii=False)
    logger.info("JSON exported to %s", path)


def build_report_dict(
    records: list[PaperRecord],
    duplicates: dict[str, list],
) -> dict[str, Any]:
    """Build a JSON-serialisable report dictionary.

    Args:
        records:    Processed and validated records.
        duplicates: Output of :func:`~extractor.duplicates.find_duplicates`.

    Returns:
        Dict with keys ``summary``, ``authors``, ``years``,
        ``incomplete``, ``duplicates``, ``records``.
    """
    total = len(records)
    inc = incomplete_report(records)

    return {
        "summary": {
            "total_records": total,
            "complete_records": total - len(inc),
            "incomplete_records": len(inc),
            "duplicate_title_groups": len(duplicates.get("by_title", [])),
            "duplicate_doi_groups": len(duplicates.get("by_doi", [])),
        },
        "authors": author_summary(records),
        "years": year_summary(records),
        "incomplete": inc,
        "duplicates": duplicates,
        "records": [
            {
                "source_file": r.source_file,
                "title": r.title,
                "authors": r.authors,
                "year": r.year,
                "doi": r.doi,
                "keywords": r.keywords,
                "abstract": r.abstract,
                "completeness_pct": _completeness_pct(r),
                "issues": r.issues,
            }
            for r in records
        ],
    }
