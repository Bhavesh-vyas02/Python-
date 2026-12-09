"""
parser.py
---------
Converts raw file content into :class:`~extractor.models.PaperRecord` objects.

Two modes are supported:
* **HTML** – detected by the presence of ``<html``, ``<meta``, or ``<title``
  (case-insensitive).  Metadata is extracted from ``<meta>`` tags first, with
  several element-based fallbacks.
* **Plain text** – labelled lines such as ``Title:``, ``Author(s):``, etc.

Public API
~~~~~~~~~~
* :func:`parse_record` – main entry point.
* :func:`split_authors` – split an author string respecting "Last, First".
* :func:`split_keywords` – split a keyword string on ``,``, ``;``, or ``|``.
* :func:`clean` – strip HTML tags, unescape entities, collapse whitespace.
"""

from __future__ import annotations

import html
import logging
import re
from html.parser import HTMLParser

from .duplicates import normalize_title
from .models import PaperRecord
from .validators import find_doi

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# HTML detection
# ---------------------------------------------------------------------------

_RE_HTML_SIGNAL = re.compile(r"<(html|meta|title)[\s>]", re.IGNORECASE)

# ---------------------------------------------------------------------------
# Plain-text label patterns (case-insensitive)
# ---------------------------------------------------------------------------

# Maps a normalised field name to the regex that recognises the label line.
# "Author(s):" is a common variant — the optional literal "(s)" is matched with
# a non-capturing group so it doesn't interfere with the trailing colon.
_LABEL_PATTERNS: dict[str, re.Pattern[str]] = {
    "title":    re.compile(r"^title\s*:", re.IGNORECASE),
    "authors":  re.compile(r"^authors?(?:\(s\))?\s*:", re.IGNORECASE),
    "year":     re.compile(r"^(?:year|published|date)\s*:", re.IGNORECASE),
    "doi":      re.compile(r"^doi\s*:", re.IGNORECASE),
    "keywords": re.compile(r"^keywords?(?:\(s\))?\s*:", re.IGNORECASE),
    "abstract": re.compile(r"^abstract\s*:", re.IGNORECASE),
}

# Any label line (used to detect when a multi-line field ends).
_ANY_LABEL = re.compile(
    r"^(?:title|authors?(?:\(s\))?|year|published|date|doi|keywords?(?:\(s\))?|abstract)\s*:",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Author splitting helpers
# ---------------------------------------------------------------------------

# "Last, First" detection: a comma followed by one or more given-name tokens
# (letters, hyphens, dots) but NOT a second comma within the same token —
# this distinguishes "Smith, John" (single author) from "Smith, John; Lee, Amy".
_RE_LAST_FIRST = re.compile(r"^[^,]+,\s*[^,;]+$")

# Delimiters for author lists that do NOT use "Last, First" format.
# Split on semicolons, " and ", " & ", or plain newlines first.
_RE_AUTHOR_DELIM_PRIMARY = re.compile(r";|\band\b|&|\n", re.IGNORECASE)

# Comma split is only applied when the author fragment does NOT look like
# "Last, First" (see split_authors logic).
_RE_COMMA = re.compile(r",")

# ---------------------------------------------------------------------------
# Keyword splitting
# ---------------------------------------------------------------------------

_RE_KW_DELIM = re.compile(r"[,;|]")

# ---------------------------------------------------------------------------
# Whitespace / tag cleaning
# ---------------------------------------------------------------------------

_RE_TAGS = re.compile(r"<[^>]+>")
_RE_WHITESPACE = re.compile(r"\s+")


# ---------------------------------------------------------------------------
# Public utility functions
# ---------------------------------------------------------------------------


def clean(text: str | None) -> str | None:
    """Strip HTML tags, unescape HTML entities, and collapse whitespace.

    Args:
        text: Raw string that may contain markup or entities.

    Returns:
        Cleaned string, or ``None`` if *text* is falsy.
    """
    if not text:
        return None
    text = _RE_TAGS.sub(" ", text)          # remove tags
    text = html.unescape(text)              # &amp; → &, &eacute; → é, …
    text = _RE_WHITESPACE.sub(" ", text)    # collapse whitespace
    return text.strip() or None


def split_authors(raw: str | None) -> list[str]:
    """Split a raw author string into individual author names.

    Strategy:
    1. Split on ``;``, ``and``, ``&``, and newlines (primary delimiters).
       Newline splitting happens on the *raw* string before ``clean()`` so
       that embedded ``\\n`` characters are honoured rather than collapsed
       into spaces.
    2. Clean each fragment individually (strips tags, unescapes entities,
       collapses whitespace).
    3. For each fragment, check whether it looks like ``"Last, First"``
       using a simple heuristic (exactly one comma, no nested semicolons).
       If so, keep it intact; otherwise split further on commas.
    4. Strip and de-duplicate while preserving order.

    Args:
        raw: Raw author string, e.g. ``"Smith, John; Doe, Jane and Lee, Amy"``.

    Returns:
        List of individual author name strings (may be empty).
    """
    if not raw:
        return []

    # Split on newlines first (before clean() collapses them to spaces),
    # then apply the remaining primary delimiters to each line.
    lines = raw.split("\n")
    pre_fragments: list[str] = []
    for line in lines:
        # Further split each line on ; / and / &
        sub = re.split(r";|\band\b|&", line, flags=re.IGNORECASE)
        pre_fragments.extend(sub)

    # Clean each fragment individually.
    fragments = [clean(f) or "" for f in pre_fragments]

    authors: list[str] = []
    seen: set[str] = set()

    for fragment in fragments:
        fragment = fragment.strip()
        if not fragment:
            continue

        # If the fragment contains a comma and does NOT look like
        # "Last, First" we split further on commas.
        if "," in fragment and not _RE_LAST_FIRST.match(fragment):
            sub_parts = _RE_COMMA.split(fragment)
            for part in sub_parts:
                part = part.strip()
                if part and part not in seen:
                    seen.add(part)
                    authors.append(part)
        else:
            if fragment not in seen:
                seen.add(fragment)
                authors.append(fragment)

    return authors


def split_keywords(raw: str | None) -> list[str]:
    """Split a keyword string on ``,``, ``;``, or ``|`` and de-duplicate.

    Args:
        raw: Comma / semicolon / pipe separated keyword string.

    Returns:
        Ordered, de-duplicated list of keyword strings.
    """
    if not raw:
        return []

    text = clean(raw) or ""
    parts = _RE_KW_DELIM.split(text)

    seen: set[str] = set()
    keywords: list[str] = []
    for part in parts:
        kw = part.strip()
        kw_lower = kw.lower()
        if kw and kw_lower not in seen:
            seen.add(kw_lower)
            keywords.append(kw)

    return keywords


# ---------------------------------------------------------------------------
# HTML parser
# ---------------------------------------------------------------------------


class _MetaCollector(HTMLParser):
    """Collect ``<meta>``, ``<title>``, ``<h1>``, and class-matched elements.

    After feeding HTML the results are available on instance attributes.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        # Raw value lists keyed by meta name/property (lowercased).
        self.meta: dict[str, list[str]] = {}
        # Content of the first <title> element.
        self.page_title: str | None = None
        # Content of the first <h1> element.
        self.h1: str | None = None
        # Content of the first element with class/id "abstract".
        self.abstract_elem: str | None = None
        # Content of the first element with class "authors".
        self.authors_elem: str | None = None

        # Internal state for capturing character data.
        self._capture: str | None = None   # which attribute to fill
        self._buf: list[str] = []

    # -- HTMLParser overrides ------------------------------------------------

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_dict = {k.lower(): (v or "") for k, v in attrs}

        if tag.lower() == "meta":
            name = (
                attr_dict.get("name", "")
                or attr_dict.get("property", "")
            ).lower()
            content = attr_dict.get("content", "")
            if name and content:
                self.meta.setdefault(name, []).append(content)
            return

        # Capture <title>
        if tag.lower() == "title" and self.page_title is None:
            self._capture = "page_title"
            self._buf = []
            return

        # Capture <h1>
        if tag.lower() == "h1" and self.h1 is None:
            self._capture = "h1"
            self._buf = []
            return

        # Capture elements with class/id "abstract" or "authors"
        classes = set(attr_dict.get("class", "").lower().split())
        elem_id = attr_dict.get("id", "").lower()

        if self.abstract_elem is None and (
            "abstract" in classes or elem_id == "abstract"
        ):
            self._capture = "abstract_elem"
            self._buf = []
            return

        if self.authors_elem is None and (
            "authors" in classes or elem_id == "authors"
        ):
            self._capture = "authors_elem"
            self._buf = []
            return

    def handle_endtag(self, tag: str) -> None:
        if self._capture is not None:
            value = " ".join(self._buf).strip()
            if value:
                setattr(self, self._capture, value)
            self._capture = None
            self._buf = []

    def handle_data(self, data: str) -> None:
        if self._capture is not None:
            self._buf.append(data)

    # -- Convenience getters -------------------------------------------------

    def first_meta(self, *names: str) -> str | None:
        """Return the first non-empty value for any of the given meta names."""
        for name in names:
            values = self.meta.get(name.lower(), [])
            if values and values[0].strip():
                return values[0].strip()
        return None

    def all_meta(self, *names: str) -> list[str]:
        """Return all values across the given meta names, in order."""
        result: list[str] = []
        for name in names:
            result.extend(v.strip() for v in self.meta.get(name.lower(), []) if v.strip())
        return result


def _parse_html(filename: str, content: str) -> PaperRecord:
    """Parse an HTML record into a :class:`PaperRecord`.

    Args:
        filename: Source file identifier.
        content:  Raw HTML string.

    Returns:
        Populated :class:`PaperRecord` (fields may be ``None`` / empty).
    """
    collector = _MetaCollector()
    try:
        collector.feed(content)
    except Exception as exc:  # noqa: BLE001
        logger.warning("HTML parser error in %s: %s", filename, exc)

    # --- title ---
    title_raw = (
        collector.first_meta("citation_title", "dc.title")
        or collector.h1
        or collector.page_title
    )
    title = clean(title_raw)

    # --- authors ---
    raw_authors = collector.all_meta("citation_author", "dc.creator")
    if raw_authors:
        # Each meta tag is a separate author entry; split each in case a
        # single tag contains a delimited list.
        authors: list[str] = []
        seen: set[str] = set()
        for raw in raw_authors:
            for a in split_authors(raw):
                if a not in seen:
                    seen.add(a)
                    authors.append(a)
    else:
        authors = split_authors(collector.authors_elem)

    # --- year ---
    year = collector.first_meta(
        "citation_publication_date", "citation_date", "dc.date"
    )

    # --- doi ---
    doi_raw = collector.first_meta("citation_doi", "dc.identifier")

    # --- keywords ---
    kw_raw = collector.first_meta("keywords", "citation_keywords")
    keywords = split_keywords(kw_raw)

    # --- abstract ---
    abstract_raw = (
        collector.first_meta("description", "dc.description")
        or collector.abstract_elem
    )
    abstract = clean(abstract_raw)

    return PaperRecord(
        source_file=filename,
        title=title,
        authors=authors,
        year=year,
        doi=find_doi(doi_raw),
        keywords=keywords,
        abstract=abstract,
        normalized_title=normalize_title(title),
        raw_doi=doi_raw,
    )


# ---------------------------------------------------------------------------
# Plain-text parser
# ---------------------------------------------------------------------------


def _parse_text(filename: str, content: str) -> PaperRecord:
    """Parse a plain-text labelled record.

    Expected format (labels are case-insensitive)::

        Title: Some Paper Title
        Author(s): Smith, John; Doe, Jane
        Year: 2021
        DOI: 10.1000/xyz123
        Keywords: ML, NLP, deep learning
        Abstract: This paper presents …
            continuation of abstract on next line.

    Multi-line values are accumulated until the next label line or a
    blank line (for non-abstract fields).  The abstract continues until
    the next label or end-of-content.

    Args:
        filename: Source file identifier.
        content:  Raw plain-text string.

    Returns:
        Populated :class:`PaperRecord`.
    """
    lines = content.splitlines()

    raw_fields: dict[str, list[str]] = {k: [] for k in _LABEL_PATTERNS}
    current_field: str | None = None

    for line in lines:
        # Detect a new label.
        matched_field: str | None = None
        for field_name, pattern in _LABEL_PATTERNS.items():
            if pattern.match(line):
                matched_field = field_name
                # Strip the label prefix to get the inline value.
                value_inline = pattern.sub("", line).strip()
                raw_fields[field_name] = [value_inline] if value_inline else []
                current_field = field_name
                break

        if matched_field:
            continue  # label consumed; continue to next line

        if current_field is None:
            continue  # preamble before any label

        stripped = line.strip()

        # For non-abstract fields, a blank line ends the value.
        if current_field != "abstract" and not stripped:
            current_field = None
            continue

        # Continuation line.
        raw_fields[current_field].append(stripped)

    # --- Assemble fields ---
    title = clean(" ".join(raw_fields["title"])) or None

    authors = split_authors(" ".join(raw_fields["authors"]))

    year_raw = " ".join(raw_fields["year"]).strip() or None

    doi_raw = " ".join(raw_fields["doi"]).strip() or None

    kw_raw = " ".join(raw_fields["keywords"]).strip()
    keywords = split_keywords(kw_raw)

    abstract_parts = [p for p in raw_fields["abstract"] if p]
    abstract = clean(" ".join(abstract_parts)) or None

    return PaperRecord(
        source_file=filename,
        title=title,
        authors=authors,
        year=year_raw,
        doi=find_doi(doi_raw),
        keywords=keywords,
        abstract=abstract,
        normalized_title=normalize_title(title),
        raw_doi=doi_raw,
    )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def parse_record(filename: str, content: str) -> PaperRecord:
    """Parse *content* into a :class:`PaperRecord`, auto-detecting format.

    HTML is detected if the content contains ``<html``, ``<meta``, or
    ``<title`` (case-insensitive).  All other content is treated as plain
    text.  Missing fields return ``None`` or ``[]``; this function never
    raises.

    Args:
        filename: Source file identifier (used to populate
                  :attr:`~extractor.models.PaperRecord.source_file`).
        content:  Raw file content.

    Returns:
        A :class:`PaperRecord` instance (may have empty/None fields).
    """
    if _RE_HTML_SIGNAL.search(content):
        return _parse_html(filename, content)
    return _parse_text(filename, content)
