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
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from typing import Any

from .config import Config
from .duplicates import normalize_title
from .models import PaperRecord
from .validators import extract_year, is_valid_year, normalize_doi

logger = logging.getLogger(__name__)

# Total number of fields that can be "complete" (title, authors, year, doi,
# keywords, abstract).
_TOTAL_FIELDS = 6


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _field_score(record: PaperRecord, config: Config | None = None) -> int:
    """Count how many of the 6 core fields are present and non-empty.

    Args:
        record: A validated :class:`~extractor.models.PaperRecord`.
        config: Year-range settings used to validate the publication year.

    Returns:
        Integer in ``[0, 6]``.
    """
    score = 0
    if record.title and record.title.strip():
        score += 1
    if any(author.strip() for author in record.authors):
        score += 1
    year = extract_year(record.year)
    if year and is_valid_year(year, config=config):
        score += 1
    if record.doi:
        score += 1
    if record.keywords:
        score += 1
    if record.abstract and record.abstract.strip():
        score += 1
    return score


def _completeness_pct(record: PaperRecord, config: Config | None = None) -> float:
    """Return completeness as a percentage (0–100).

    Args:
        record: A validated :class:`~extractor.models.PaperRecord`.
        config: Year-range settings used to validate the publication year.

    Returns:
        Float percentage rounded to one decimal place.
    """
    return round(_field_score(record, config) / _TOTAL_FIELDS * 100, 1)


def _norm_author(author: str) -> str:
    """Canonicalize author spelling for grouping, including surname-first forms.

    Args:
        author: Raw author name string.

    Returns:
        Accent-free, casefolded author key.
    """
    decomposed = unicodedata.normalize("NFKD", author)
    plain = "".join(
        char for char in decomposed
        if not unicodedata.category(char).startswith("M")
    )
    plain = re.sub(r"\s+", " ", plain).strip().casefold()
    if "," in plain:
        parts = [part.strip().rstrip(".") for part in plain.split(",", 1)]
        if all(parts):
            plain = f"{parts[1]} {parts[0]}"
    tokens = [token.rstrip(".") for token in plain.split()]
    return " ".join(token for token in tokens if token)


def _publication_clusters(records: list[PaperRecord]) -> list[list[int]]:
    """Return connected groups of records sharing a normalized title or DOI."""
    parents = list(range(len(records)))

    def find(index: int) -> int:
        """Return the representative index for one record cluster."""
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    def union(first: int, second: int) -> None:
        """Merge two records into one duplicate-publication cluster."""
        first_root = find(first)
        second_root = find(second)
        if first_root != second_root:
            parents[second_root] = first_root

    seen_titles: dict[str, int] = {}
    seen_dois: dict[str, int] = {}
    for index, record in enumerate(records):
        title_key = record.normalized_title or normalize_title(record.title)
        doi_key = normalize_doi(record.doi or record.raw_doi)
        for key, seen in ((title_key, seen_titles), (doi_key, seen_dois)):
            if key:
                if key in seen:
                    union(index, seen[key])
                else:
                    seen[key] = index

    groups: dict[int, list[int]] = defaultdict(list)
    for index in range(len(records)):
        groups[find(index)].append(index)
    return list(groups.values())


# ---------------------------------------------------------------------------
# Public report builders
# ---------------------------------------------------------------------------


def author_summary(
    records: list[PaperRecord],
    config: Config | None = None,
) -> dict[str, dict[str, Any]]:
    """Build author publication counts, merging spelling and duplicate variants.

    Each author entry contains:
    * ``"publication_count"`` and its compatibility alias ``"paper_count"``.
    * ``"years"``, ``"titles"``, ``"source_files"``, and ``"merged_names"``.
    * ``"duplicate_records"`` – duplicate source records collapsed for the author.

    Multi-author papers count toward **each** author.

    Args:
        records: Processed and validated records.
        config: Year-range settings for publication-year reporting.

    Returns:
        Entries keyed by canonical author name, sorted by count then display name.
    """
    display_counts: dict[str, Counter[str]] = defaultdict(Counter)
    clusters = _publication_clusters(records)
    accumulated: dict[str, dict[str, Any]] = {}

    for record in records:
        record_display_names: dict[str, set[str]] = defaultdict(set)
        for author in record.authors:
            display = re.sub(r"\s+", " ", author).strip()
            key = _norm_author(display)
            if display and key:
                record_display_names[key].add(display)
        for key, spellings in record_display_names.items():
            for spelling in spellings:
                display_counts[key][spelling] += 1

    for cluster in clusters:
        authors_in_cluster: dict[str, list[int]] = defaultdict(list)
        for index in cluster:
            record_keys = {
                _norm_author(author)
                for author in records[index].authors
                if author.strip() and _norm_author(author)
            }
            for key in record_keys:
                authors_in_cluster[key].append(index)

        for key, author_record_indexes in authors_in_cluster.items():
            entry = accumulated.setdefault(
                key,
                {
                    "publication_count": 0,
                    "paper_count": 0,
                    "years": set(),
                    "titles": [],
                    "source_files": [],
                    "duplicate_records": 0,
                },
            )
            entry["publication_count"] += 1
            entry["paper_count"] += 1
            entry["duplicate_records"] += max(0, len(author_record_indexes) - 1)
            for index in author_record_indexes:
                record = records[index]
                year = extract_year(record.year)
                if year and is_valid_year(year, config=config):
                    entry["years"].add(year)
                title = record.title or "(untitled)"
                if title not in entry["titles"]:
                    entry["titles"].append(title)
                if record.source_file not in entry["source_files"]:
                    entry["source_files"].append(record.source_file)

    display_names = {
        key: sorted(
            spellings,
            key=lambda name: (-spellings[name], name.casefold(), name),
        )[0]
        for key, spellings in display_counts.items()
        if key in accumulated and spellings
    }
    ordered_keys = sorted(
        accumulated,
        key=lambda key: (
            -accumulated[key]["publication_count"],
            display_names.get(key, key).casefold(),
        ),
    )

    summary: dict[str, dict[str, Any]] = {}
    for key in ordered_keys:
        entry = accumulated[key]
        display_name = display_names.get(key, key)
        variants = sorted(
            name for name in display_counts[key]
            if name != display_name
        )
        summary[key] = {
            "display_name": display_name,
            "publication_count": entry["publication_count"],
            "paper_count": entry["paper_count"],
            "years": sorted(entry["years"]),
            "titles": entry["titles"],
            "source_files": entry["source_files"],
            "merged_names": variants,
            "duplicate_records": entry["duplicate_records"],
        }

    return summary


def year_summary(
    records: list[PaperRecord],
    config: Config | None = None,
) -> dict[str, int]:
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
        if year and is_valid_year(year, config=config):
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


def incomplete_report(
    records: list[PaperRecord],
    config: Config | None = None,
) -> list[dict]:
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
                "completeness_pct": _completeness_pct(record, config),
            }
        )
    return result


# ---------------------------------------------------------------------------
# Console printer
# ---------------------------------------------------------------------------

_SEP = "=" * 70
_THIN = "-" * 70


def _header(text: str) -> str:
    """Return a consistently delimited console section heading."""
    return f"\n{_SEP}\n  {text}\n{_SEP}"


def _configure_console_output() -> None:
    """Use UTF-8 for Unicode report labels when stdout supports reconfiguration."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")


def print_console_report(
    records: list[PaperRecord],
    duplicates: dict[str, list],
    out_folder: str | None = None,
    config: Config | None = None,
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
        config:     Year-range settings for year and completeness reporting.
    """
    _configure_console_output()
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
    a_summary = author_summary(records, config)
    print(
        "  Records with no authors: "
        f"{sum(not any(a.strip() for a in r.authors) for r in records)}"
    )
    if not a_summary:
        print("  (no authors found)")
    else:
        duplicate_records = len(records) - len(_publication_clusters(records))
        print(
            f"  Publication counts are deduplicated "
            f"(includes {duplicate_records} duplicate records)."
        )
        print(f"\n  {'Author':<32} {'Publications':>12}  Years")
        print(f"  {'-' * 32} {'-' * 12}  {'-' * 20}")
        for entry in a_summary.values():
            years_str = ", ".join(entry["years"]) or "—"
            print(
                f"  {entry['display_name']:<32} "
                f"{entry['publication_count']:>12}  {years_str}"
            )
            if entry["merged_names"]:
                print(f"    Merged spellings: {', '.join(entry['merged_names'])}")
            if entry["duplicate_records"]:
                print(
                    f"    Duplicate records collapsed: "
                    f"{entry['duplicate_records']}"
                )
            print(f"    Titles: {' | '.join(entry['titles'])}")
            print(
                "    Source files: "
                + ", ".join(os.path.basename(f) for f in entry["source_files"])
            )

    # ------------------------------------------------------------------ #
    print(_header("YEAR-WISE BREAKDOWN"))
    y_summary = year_summary(records, config)
    if not y_summary:
        print("  (no year data)")
    else:
        col_w = max(len(k) for k in y_summary) + 2
        for year_key, count in y_summary.items():
            bar = "█" * count
            print(f"  {year_key:<{col_w}} {count:>4}  {bar}")

    # ------------------------------------------------------------------ #
    print(_header("INCOMPLETE RECORDS"))
    inc_report = incomplete_report(records, config)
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
            print(f"    Titles: {' | '.join(grp['raw_titles'])}")
            if grp["conflict"]:
                print(f"    ⚠ CONFLICT: {grp['note']}")

    if doi_groups:
        has_dups = True
        print("\n  By DOI:")
        for grp in doi_groups:
            print(f"\n    Key   : {grp['key']}")
            print(f"    Files : {', '.join(os.path.basename(f) for f in grp['files'])}")
            titles_str = " | ".join(t or "(none)" for t in grp["raw_titles"])
            print(f"    Titles: {titles_str}")
            if grp["conflict"]:
                print(f"    ⚠ CONFLICT: {grp['note']}")

    if not has_dups:
        print("  No duplicates found.")

    print(f"\n{_SEP}\n")


# ---------------------------------------------------------------------------
# Export functions
# ---------------------------------------------------------------------------


def export_csv(
    records: list[PaperRecord],
    path: str,
    config: Config | None = None,
) -> None:
    """Write all records to a CSV file at *path*.

    Columns: source_file, title, authors, year, doi, keywords, abstract,
    completeness_pct, issues.

    List fields (authors, keywords, issues) are joined with ``" | "``.

    Args:
        records: Records to export.
        path:    Destination file path.
        config:  Year-range settings used for completeness values.
    """
    fieldnames = [
        "source_file",
        "title",
        "authors",
        "year",
        "doi",
        "raw_doi",
        "normalized_title",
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
                    "raw_doi": r.raw_doi or "",
                    "normalized_title": r.normalized_title,
                    "keywords": " | ".join(r.keywords),
                    "abstract": (r.abstract or "")[:300],
                    "completeness_pct": _completeness_pct(r, config),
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
    config: Config | None = None,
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
    inc = incomplete_report(records, config)
    authors = author_summary(records, config)
    records_without_authors = sum(
        not any(author.strip() for author in record.authors)
        for record in records
    )

    return {
        "summary": {
            "total_records": total,
            "complete_records": total - len(inc),
            "incomplete_records": len(inc),
            "duplicate_title_groups": len(duplicates.get("by_title", [])),
            "duplicate_doi_groups": len(duplicates.get("by_doi", [])),
            "records_without_authors": records_without_authors,
        },
        "authors": authors,
        "author_counts": list(authors.values()),
        "records_without_authors": records_without_authors,
        "years": year_summary(records, config),
        "incomplete": inc,
        "duplicates": duplicates,
        "records": [
            {
                "source_file": r.source_file,
                "title": r.title,
                "authors": r.authors,
                "year": r.year,
                "doi": r.doi,
                "raw_doi": r.raw_doi,
                "normalized_title": r.normalized_title,
                "keywords": r.keywords,
                "abstract": r.abstract,
                "completeness_pct": _completeness_pct(r, config),
                "issues": r.issues,
            }
            for r in records
        ],
    }


def export_author_counts_csv(
    records: list[PaperRecord],
    path: str,
    config: Config | None = None,
) -> None:
    """Write deduplicated per-author publication counts to a CSV file.

    Args:
        records: Processed records to summarize.
        path: Destination CSV path.
        config: Year-range settings for publication-year reporting.
    """
    fieldnames = [
        "author",
        "publication_count",
        "years",
        "titles",
        "source_files",
        "merged_names",
        "duplicate_records",
    ]
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for entry in author_summary(records, config).values():
            writer.writerow(
                {
                    "author": entry["display_name"],
                    "publication_count": entry["publication_count"],
                    "years": " | ".join(entry["years"]),
                    "titles": " | ".join(entry["titles"]),
                    "source_files": " | ".join(entry["source_files"]),
                    "merged_names": " | ".join(entry["merged_names"]),
                    "duplicate_records": entry["duplicate_records"],
                }
            )
    logger.info("Author publication counts exported to %s", path)
