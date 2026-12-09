"""
main.py
-------
CLI entry point for the paper metadata extractor.

Usage::

    python main.py <input_folder> [--out reports/] [--format console|csv|json|all]

Pipeline:
    load → parse → validate → find_duplicates → reports → output

Each record's parsing is wrapped in try/except so a single bad file
never aborts the whole run.

Exit codes:
    0 – success
    1 – invalid / missing input folder
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys

# Ensure the project root is on the path when run directly.
sys.path.insert(0, os.path.dirname(__file__))

from extractor.loader import load_records
from extractor.config import Config
from extractor.parser import parse_record
from extractor.validators import validate_record
from extractor.duplicates import find_duplicates
from extractor.reports import (
    print_console_report,
    export_csv,
    export_json,
    build_report_dict,
    export_author_counts_csv,
)
from extractor.models import PaperRecord

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)-8s %(name)s: %(message)s",
)
logger = logging.getLogger("main")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_arg_parser() -> argparse.ArgumentParser:
    """Build and return the argument parser.

    Returns:
        Configured :class:`argparse.ArgumentParser`.
    """
    parser = argparse.ArgumentParser(
        prog="paper_metadata_extractor",
        description="Extract and validate metadata from research paper HTML/text files.",
    )
    parser.add_argument(
        "input_folder",
        help="Path to the folder containing .html / .htm / .txt record files.",
    )
    parser.add_argument(
        "--out",
        default="reports",
        metavar="DIR",
        help="Output directory for CSV/JSON reports (default: reports/).",
    )
    parser.add_argument(
        "--format",
        choices=["console", "csv", "json", "all"],
        default="console",
        help="Output format (default: console).",
    )
    parser.add_argument(
        "--min-year",
        type=int,
        default=None,
        help="Inclusive minimum publication year (overrides --config).",
    )
    parser.add_argument(
        "--max-year",
        type=int,
        default=None,
        help="Inclusive maximum publication year (overrides --config).",
    )
    parser.add_argument(
        "--config",
        metavar="PATH",
        help="Optional JSON config file with min_year and max_year values.",
    )
    return parser


def resolve_config(
    config_path: str | None,
    cli_min_year: int | None,
    cli_max_year: int | None,
) -> Config:
    """Load defaults, apply a JSON config, then apply CLI year overrides."""
    defaults = Config()
    values: dict[str, int] = {
        "min_year": defaults.min_year,
        "max_year": defaults.max_year,
    }
    if config_path:
        with open(config_path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ValueError("config file must contain a JSON object")
        unknown = set(data) - {"min_year", "max_year"}
        if unknown:
            raise ValueError(
                "unknown config key(s): " + ", ".join(sorted(unknown))
            )
        values.update(data)
    if cli_min_year is not None:
        values["min_year"] = cli_min_year
    if cli_max_year is not None:
        values["max_year"] = cli_max_year
    return Config(**values)


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------


def run_pipeline(
    input_folder: str,
    config: Config | None = None,
) -> tuple[list[PaperRecord], dict]:
    """Execute the full extraction pipeline.

    Steps:
    1. Load raw ``(identifier, content)`` pairs from *input_folder*.
    2. Parse each pair into a :class:`~extractor.models.PaperRecord`.
    3. Validate each record (appends issues in-place).
    4. Detect duplicates (appends issues in-place).

    Args:
        input_folder: Path to the directory to process.

    Returns:
        ``(records, duplicates)`` tuple.
    """
    # Step 1 – load
    raw_pairs = load_records(input_folder)
    logger.info("Loaded %d raw record(s).", len(raw_pairs))

    # Step 2 – parse
    records: list[PaperRecord] = []
    for filename, content in raw_pairs:
        try:
            record = parse_record(filename, content)
            records.append(record)
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to parse '%s': %s", filename, exc)
            # Create a minimal error record so the file is still accounted for.
            error_record = PaperRecord(
                source_file=filename,
                title=None,
                authors=[],
                year=None,
                doi=None,
                keywords=[],
                abstract=None,
                issues=[f"Parse error: {exc}"],
            )
            records.append(error_record)

    # Step 3 – validate
    for record in records:
        try:
            validate_record(record, config)
        except Exception as exc:  # noqa: BLE001
            logger.error("Validation error for '%s': %s", record.source_file, exc)
            record.issues.append(f"Validation error: {exc}")

    # Step 4 – duplicates
    duplicates = find_duplicates(records)

    return records, duplicates


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def produce_output(
    records: list[PaperRecord],
    duplicates: dict,
    out_folder: str,
    fmt: str,
    config: Config | None = None,
) -> None:
    """Write output in the requested format(s).

    Args:
        records:    Processed and validated records.
        duplicates: Duplicate-detection results.
        out_folder: Directory for file-based outputs.
        fmt:        One of ``"console"``, ``"csv"``, ``"json"``, ``"all"``.
    """
    if fmt in ("console", "all"):
        print_console_report(records, duplicates, out_folder, config)

    if fmt in ("csv", "all"):
        csv_path = os.path.join(out_folder, "records.csv")
        export_csv(records, csv_path, config)
        print(f"CSV written to: {csv_path}")
        author_csv_path = os.path.join(
            out_folder, "author_publication_counts.csv"
        )
        export_author_counts_csv(records, author_csv_path, config)
        print(f"Author counts CSV written to: {author_csv_path}")

    if fmt in ("json", "all"):
        json_path = os.path.join(out_folder, "report.json")
        report_dict = build_report_dict(records, duplicates, config)
        export_json(report_dict, json_path)
        print(f"JSON written to: {json_path}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """Parse arguments, run the pipeline, and produce output.

    Returns:
        Exit code: ``0`` on success, ``1`` on folder error.
    """
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        config = resolve_config(
            args.config,
            args.min_year,
            args.max_year,
        )
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    # Validate input folder.
    try:
        # load_records will raise FileNotFoundError / NotADirectoryError.
        raw_pairs = load_records(args.input_folder)
    except (FileNotFoundError, NotADirectoryError) as exc:
        logger.error("%s", exc)
        return 1

    # Re-run via pipeline helper (which also parses / validates / dedupes).
    try:
        records, duplicates = run_pipeline(args.input_folder, config)
    except Exception as exc:  # noqa: BLE001
        logger.error("Unexpected pipeline error: %s", exc)
        return 1

    # Produce output.
    os.makedirs(args.out, exist_ok=True)
    produce_output(records, duplicates, args.out, args.format, config)

    # Final summary.
    total = len(records)
    incomplete = sum(1 for r in records if r.issues)
    complete = total - incomplete
    n_dup_groups = (
        len(duplicates.get("by_title", []))
        + len(duplicates.get("by_doi", []))
    )

    print(
        f"\nDone.  Total: {total}  |  Complete: {complete}  "
        f"|  Incomplete: {incomplete}  |  Duplicate groups: {n_dup_groups}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
