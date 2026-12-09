"""
loader.py
---------
Scans a folder tree for .html / .htm / .txt files and returns raw
(identifier, content) pairs ready for parsing.

A single file may contain multiple records separated by a line of
equals signs (four or more ``=`` characters).  Each section becomes a
separate entry identified as ``filename#0``, ``filename#1``, etc.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

# A separator line is four or more '=' characters (optionally surrounded
# by whitespace) on a line by itself.
_SEPARATOR = "===="

_SUPPORTED_EXTENSIONS = {".html", ".htm", ".txt"}


def _read_file(path: str) -> str:
    """Read *path* as UTF-8, falling back to latin-1 on decode errors.

    Args:
        path: Absolute or relative filesystem path to read.

    Returns:
        File contents as a string.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except UnicodeDecodeError:
        logger.warning("UTF-8 decode failed for %s; retrying with latin-1.", path)
        with open(path, encoding="latin-1") as fh:
            return fh.read()


def _split_records(content: str) -> list[str]:
    """Split *content* on separator lines (``====``).

    Args:
        content: Raw file text.

    Returns:
        List of non-empty record strings.
    """
    sections: list[str] = []
    current_lines: list[str] = []

    for line in content.splitlines():
        stripped = line.strip()
        if stripped and all(ch == "=" for ch in stripped) and len(stripped) >= 4:
            sections.append("\n".join(current_lines))
            current_lines = []
        else:
            current_lines.append(line)

    # Append the final (or only) section.
    sections.append("\n".join(current_lines))

    return [s for s in sections if s.strip()]


def load_records(folder: str) -> list[tuple[str, str]]:
    """Recursively scan *folder* and return ``(identifier, content)`` pairs.

    Each supported file is read and split into one or more record sections.
    If a file contains a single section, the identifier is the file path.
    If it contains multiple sections, identifiers are ``path#0``, ``path#1``, …

    Args:
        folder: Path to the directory to scan.

    Returns:
        A list of ``(identifier, raw_text)`` tuples.

    Raises:
        FileNotFoundError: If *folder* does not exist.
        NotADirectoryError: If *folder* is not a directory.
    """
    if not os.path.exists(folder):
        raise FileNotFoundError(
            f"Input folder not found: '{folder}'"
        )
    if not os.path.isdir(folder):
        raise NotADirectoryError(
            f"Expected a directory but got a file: '{folder}'"
        )

    results: list[tuple[str, str]] = []

    for dirpath, _dirnames, filenames in os.walk(folder):
        for filename in sorted(filenames):
            ext = os.path.splitext(filename)[1].lower()
            if ext not in _SUPPORTED_EXTENSIONS:
                continue

            full_path = os.path.join(dirpath, filename)
            content = _read_file(full_path)

            if not content.strip():
                logger.warning("Skipping empty file: %s", full_path)
                continue

            sections = _split_records(content)

            if len(sections) == 1:
                results.append((full_path, sections[0]))
            else:
                for idx, section in enumerate(sections):
                    results.append((f"{full_path}#{idx}", section))

    logger.info("Loaded %d record(s) from '%s'.", len(results), folder)
    return results
