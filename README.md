# paper_metadata_extractor

A pure Python 3.10+ tool that scans a folder of saved HTML abstracts and plain-text research records, extracts bibliographic metadata, identifies incomplete records, and detects duplicates. No external dependencies — only the standard library.

---

## Quick Start

```bash
# Console report (default)
python main.py sample_data

# All output formats: console + CSV + JSON written to reports/
python main.py sample_data --format all

# Write reports to a custom folder
python main.py sample_data --out my_reports --format all
```

Exit code is `0` on success, `1` if the input folder is missing or not a directory.

---

## Project Structure

```
paper_metadata_extractor/
├── main.py                   CLI entry point; orchestrates the pipeline
├── extractor/
│   ├── __init__.py           Re-exports all public symbols
│   ├── models.py             PaperRecord dataclass
│   ├── loader.py             Recursive file scanner and multi-record splitter
│   ├── parser.py             HTML and plain-text parsers; author/keyword helpers
│   ├── validators.py         Year, DOI regex validators; record-level validation
│   ├── duplicates.py         Title/DOI duplicate detection
│   └── reports.py            Console printer, CSV and JSON exporters
├── sample_data/              12 test files covering all edge cases (see below)
├── tests/
│   └── test_extractor.py     72 unit + integration tests (unittest)
└── reports/                  Created at run-time; receives records.csv, report.json
```

---

## CLI Reference

| Argument | Default | Description |
|---|---|---|
| `input_folder` | *(required)* | Folder to scan recursively for `.html`, `.htm`, `.txt` |
| `--out DIR` | `reports/` | Destination for CSV and JSON output files |
| `--format` | `console` | `console`, `csv`, `json`, or `all` |

---

## Pipeline

```
load_records()
    └─ Recursive scan for .html/.htm/.txt
    └─ UTF-8 read with latin-1 fallback
    └─ Split multi-record files on "====" separators
         │
         ▼
parse_record()          (per record, wrapped in try/except)
    └─ Auto-detect HTML vs plain text
    └─ Extract title, authors, year, doi, keywords, abstract
         │
         ▼
validate_record()       (per record, in-place)
    └─ Append issue strings for missing/invalid fields
    └─ Normalise DOI in-place
         │
         ▼
find_duplicates()       (whole corpus)
    └─ Group by normalised title  →  flag conflicts (same title, diff DOI)
    └─ Group by normalised DOI    →  flag conflicts (same DOI, diff title)
    └─ Append issue strings to affected records
         │
         ▼
reports / output
    └─ Console: aligned columns, bar chart, per-record issues
    └─ CSV:  records.csv (one row per record)
    └─ JSON: report.json (summary + full data)
```

---

## Module Design Notes

### `models.py`
`PaperRecord` is a plain `@dataclass` with no methods — it is a data bag. The `issues` field accumulates strings from both the validator and the duplicate detector, so callers never need to merge results manually.

### `loader.py`
Files are split on any line consisting entirely of four or more `=` characters. A file with a single section gets the filename as its identifier; files with multiple sections get `filename#0`, `filename#1`, etc. Empty files are skipped with a `logging.warning`.

### `parser.py`
HTML detection is a lightweight regex check for `<html`, `<meta`, or `<title` — no full DOM parse is required to decide mode.

**HTML extraction priority order:**

| Field | Primary | Fallback |
|---|---|---|
| title | `<meta name="citation_title">` / `dc.title` | `<h1>` → `<title>` |
| authors | All `citation_author` / `dc.creator` tags | element with `class="authors"` |
| year | `citation_publication_date` / `citation_date` / `dc.date` | — |
| doi | `citation_doi` / `dc.identifier` | — |
| keywords | `keywords` / `citation_keywords` | — |
| abstract | `description` / `dc.description` | element with `class`/`id` `"abstract"` |

**Plain-text parsing** accumulates multi-line values: once a label like `Abstract:` is matched, subsequent non-label lines are appended until the next label or (for non-abstract fields) a blank line.

**`split_authors`** strategy:
1. Split on newlines *before* `clean()` so embedded `\n` characters are honoured rather than collapsed into spaces.
2. Split each line further on `;`, `and`, `&`.
3. Apply a "Last, First" heuristic — a fragment with exactly one comma and no semicolons is kept intact, preventing `"Smith, John"` from being split into two tokens.
4. Remaining fragments are split on commas.

**`split_keywords`** splits on `,`, `;`, or `|` and case-insensitively de-duplicates.

**`clean`** strips HTML tags, unescapes entities (`&amp;` → `&`, `&eacute;` → `é`, etc.) via `html.unescape`, and collapses whitespace.

### `validators.py`
All six regexes are compiled once at module level with explanatory comments. Key design decisions:

- `extract_year` uses `\b(\d{4})\b` — word boundaries prevent `"20211"` from yielding `"2021"`, so a 5-digit "year" produces `None` (reported as "Missing year") rather than a silently wrong value.
- `is_valid_year` applies the strict pattern `^(19|20)\d{2}$` *and* an integer range check so `"1850"` and `"2099"` are both rejected.
- `find_doi` strips URL prefixes (`https://doi.org/`, `http://dx.doi.org/`, `doi:`) before pattern matching, then trims trailing punctuation and lowercases the result.
- `validate_record` normalises `record.doi` in-place so downstream code always works with clean lowercase DOIs.

### `duplicates.py`
`normalize_title` applies four steps in order: lowercase → strip all punctuation → collapse whitespace → drop leading articles (`the`/`a`/`an`). This makes `"Deep Learning for NLP!"` and `"DEEP LEARNING FOR NLP!"` identical keys.

`find_duplicates` builds two `defaultdict(list)` groups (by title, by DOI) and reports only groups of two or more. A *conflict* is flagged when the same normalised title maps to different DOIs, or the same normalised DOI maps to different titles.

### `reports.py`
- `author_summary` counts multi-author papers toward each author independently.
- `year_summary` sorts valid years ascending and appends `"Unknown/Invalid"` last.
- `incomplete_report` computes a **completeness score** as the fraction of the six core fields (title, authors, year, doi, keywords, abstract) that are present and valid.
- `export_csv` joins list fields with `" | "` and truncates abstracts to 300 characters to keep the file readable.
- `export_json` serialises the full report dict with `json.dump(..., ensure_ascii=False)` so accented characters are preserved.

---

## Running the Tests

```bash
python -m unittest discover -s tests -v
```

**72 tests** across 7 test classes:

| Class | What it covers |
|---|---|
| `TestSplitAuthors` | Semicolon, `and`, `&`, newline delimiters; "Last, First" preservation; deduplication |
| `TestIsValidYear` | Boundary years 1900/2000, 5-digit strings, alpha strings, range violations |
| `TestFindDoi` | URL form, `doi:` prefix, bare DOI, embedded-in-text, trailing punctuation |
| `TestNormalizeTitle` | Punctuation stripping, case folding, leading article removal |
| `TestFindDuplicates` | Title groups, DOI groups, conflict flags, issue annotation, None-safe |
| `TestSplitKeywords` | Comma/semicolon/pipe split, deduplication |
| `TestExtractYear` | Bare year, date strings, ISO dates, 5-digit rejection |
| `TestEndToEnd` | Full pipeline over `sample_data/`; asserts ≥5 incomplete records, ≥2 duplicate groups, HTML entity unescaping, graceful garbled-file handling |

---

## Sample Data — Edge Case Coverage

| File | Edge case tested |
|---|---|
| `paper_01_valid.html` | Fully valid HTML record — zero issues expected |
| `paper_02_many_authors.html` | Six authors in separate `citation_author` tags |
| `paper_03_many_authors_text.txt` | Four authors in `"Last, First and Last, First"` format |
| `paper_04_missing_doi.txt` | Valid record with no DOI → "Missing DOI" issue |
| `paper_05_invalid_years.txt` | Three records (separated by `====`) with years `"20211"`, `"abcd"`, `"1850"` |
| `paper_06_dup_title_a.html` | "Deep Learning for NLP" — one half of a title duplicate |
| `paper_07_dup_title_b.txt` | "DEEP LEARNING FOR NLP!" — same normalised title, different DOI → conflict |
| `paper_08_dup_doi.html` | DOI given as `https://doi.org/10.1000/ABC.123` (URL form) |
| `paper_09_doi_formats.txt` | Same DOI as paper_08 given as `doi:10.1000/ABC.123` → DOI duplicate + title conflict |
| `paper_10_html_entities.html` | Title and authors contain `&eacute;`, `&uuml;`, `&amp;` |
| `paper_11_missing_fields.txt` | Valid title/authors/year/DOI but no keywords or abstract |
| `paper_12_garbled.txt` | Garbage bytes and symbols — all fields None, 0% completeness |

---

## Output Files

After `--format all` or `--format csv`/`json`:

| File | Contents |
|---|---|
| `reports/records.csv` | One row per record: all fields + completeness % + issues |
| `reports/report.json` | Full report: summary stats, author breakdown, year counts, incomplete list, duplicate groups, all records |

---

## Design Constraints

- **Standard library only** — `re`, `html`, `html.parser`, `csv`, `json`, `argparse`, `logging`, `collections`, `dataclasses`, `unittest`.
- **No silent failures** — every record's parsing is wrapped in `try/except`; errors are logged and a minimal error record is added so the final count is always accurate.
- **No mutation of original content** — `validate_record` appends to `issues` and normalises `doi` in-place (both are explicitly owned by the record), but never modifies `title`, `authors`, `year`, `keywords`, or `abstract`.
- **Python 3.10+** — uses `str | None` union syntax in type hints (PEP 604).
