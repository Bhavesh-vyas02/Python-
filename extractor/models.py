"""
models.py
---------
Core data model for the paper metadata extractor.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class PaperRecord:
    """Represents a single research paper record extracted from a file.

    Attributes:
        source_file: Path or identifier of the originating file (may include
                     a ``#index`` suffix when a file contains multiple records).
        title:       Extracted paper title, or ``None`` if not found.
        authors:     List of author names (may be empty).
        year:        Raw year string as found in the source; may be invalid.
        doi:         Digital Object Identifier string, or ``None``.
        keywords:    List of keyword strings (de-duplicated by the parser).
        abstract:    Full abstract text, or ``None`` if absent.
        issues:      Validation / duplicate issues accumulated during processing.
    """

    source_file: str
    title: str | None
    authors: list[str]
    year: str | None
    doi: str | None
    keywords: list[str]
    abstract: str | None
    issues: list[str] = field(default_factory=list)
