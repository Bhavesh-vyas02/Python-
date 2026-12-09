"""
extractor package
-----------------
Exposes the main pipeline components for the paper metadata extractor.
"""

from .models import PaperRecord
from .config import Config, DEFAULT_MIN_YEAR, DEFAULT_MAX_YEAR
from .loader import load_records
from .parser import parse_record, split_authors, split_keywords, clean
from .validators import (
    extract_year,
    is_valid_year,
    find_doi,
    is_valid_doi,
    normalize_doi,
    validate_record,
)
from .duplicates import normalize_title, find_duplicates
from .reports import (
    author_summary,
    year_summary,
    incomplete_report,
    print_console_report,
    export_csv,
    export_author_counts_csv,
    export_json,
    build_report_dict,
)

__all__ = [
    "PaperRecord",
    "Config",
    "DEFAULT_MIN_YEAR",
    "DEFAULT_MAX_YEAR",
    "load_records",
    "parse_record",
    "split_authors",
    "split_keywords",
    "clean",
    "extract_year",
    "is_valid_year",
    "find_doi",
    "is_valid_doi",
    "normalize_doi",
    "validate_record",
    "normalize_title",
    "find_duplicates",
    "author_summary",
    "year_summary",
    "incomplete_report",
    "print_console_report",
    "export_csv",
    "export_author_counts_csv",
    "export_json",
    "build_report_dict",
]
