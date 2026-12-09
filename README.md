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
│   ├── config.py             Shared configurable validation settings
│   ├── loader.py             Recursive file scanner and multi-record splitter
│   ├── parser.py             HTML and plain-text parsers; author/keyword helpers
│   ├── validators.py         Year, DOI regex validators; record-level validation
│   ├── duplicates.py         Title/DOI duplicate detection
│   └── reports.py            Console printer, CSV and JSON exporters
├── sample_data/              Sample records covering parsing and normalization cases
├── tests/
│   └── test_extractor.py     Unit + integration tests (unittest)
└── reports/                  Created at run-time; receives record and author reports
```

---

## CLI Reference

| Argument | Default | Description |
|---|---|---|
| `input_folder` | *(required)* | Folder to scan recursively for `.html`, `.htm`, `.txt` |
| `--out DIR` | `reports/` | Destination for CSV and JSON output files |
| `--format` | `console` | `console`, `csv`, `json`, or `all` |
| `--min-year` | `1900` | Inclusive minimum publication year |
| `--max-year` | current year + 1 | Inclusive maximum publication year |
| `--config PATH` | — | Optional JSON config (`{"min_year": 1900, "max_year": 2027}`) |

---

## Title and DOI Normalization

`normalize_title()` is the single title-comparison key used by duplicate
detection. It applies NFKD Unicode normalization and removes accents, casefolds,
unescapes HTML entities, replaces punctuation and symbols with spaces, collapses
whitespace, and removes a leading `the`, `a`, or `an`. Thus the following titles
share the key `deep learning for nlp`:

```text
Deep Learning for NLP
DEEP LEARNING FOR NLP!
  deep   learning,  for NLP
The Deep-Learning for NLP
```

An empty or missing title has an empty key and is never grouped as a duplicate.
The parser stores this key in `PaperRecord.normalized_title`; original titles are
preserved for display and duplicate reports include every raw title.

`normalize_doi()` strips common DOI/URL prefixes and enclosing punctuation,
URL-decodes the identifier, lowercases it, and accepts only
`^10\.\d{4,9}/\S+$`. The normalized DOI is used for duplicate grouping, while
`raw_doi` preserves the input so malformed values can be reported accurately.

## Year Configuration

Defaults are `DEFAULT_MIN_YEAR = 1900` and `DEFAULT_MAX_YEAR = current year + 1`.
Use CLI flags or a JSON config file; CLI values override file values, and file
values override defaults. Invalid ranges (`min_year > max_year`) stop the run
with exit code 1. A custom range outside 1900–2099 uses a generic four-digit
year format check so those bounds can be used.

```bash
python main.py sample_data --min-year 1800 --max-year 2030 --format all
python main.py sample_data --config year-range.json
```

## Author Publication Counts

Author keys strip accents, collapse whitespace, casefold, and remove periods
from initials; surname-first `Kumar, A.` and given-name-first `A. Kumar` forms
are merged when they can be unambiguously recognized. The most common original
spelling is displayed, with other spellings listed as merged names. Each paper
counts once per author, even when an author repeats within a record. Records
sharing a normalized title or DOI are treated as one publication for counts;
their source files and observed titles remain available in the report. Records
without non-empty authors are counted separately.

The console shows an `Author | Publications | Years` table. JSON includes both
the compatibility `authors` mapping and an `author_counts` list. CSV/all output
also writes `author_publication_counts.csv`.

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
    └─ Normalize DOI in-place and validate against the configured year range
         │
         ▼
find_duplicates()       (whole corpus)
    └─ Group by normalized title  →  flag conflicts (same title, diff DOI)
    └─ Group by normalized DOI    →  flag conflicts (same DOI, diff title)
    └─ Append issue strings to affected records
         │
         ▼
reports / output
    └─ Console: aligned tables, per-record issues, duplicate raw titles
    └─ CSV:  records.csv and author_publication_counts.csv
    └─ JSON: report.json (summary + author counts + full data)
```

---

## Module Design Notes

### `models.py`
`PaperRecord` is a plain `@dataclass` with no methods — it is a data bag. The
`normalized_title` comparison key and `raw_doi` input are retained alongside
the display title and normalized DOI. The `issues` field accumulates strings
from both the validator and duplicate detector.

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
Regex patterns are compiled at module level with explanatory comments. Key design decisions:

- `extract_year` uses `\b(\d{4})\b` — word boundaries prevent `"20211"` from yielding `"2021"`, so a 5-digit "year" produces `None` (reported as "Missing year") rather than a silently wrong value.
- `is_valid_year` applies the strict `^(19|20)\d{2}$` pattern for ranges inside 1900–2099 and a generic four-digit pattern for ranges outside it.
- `normalize_doi` is the canonical DOI cleaner; `find_doi` also extracts a DOI from surrounding citation text and delegates cleanup to it.
- `validate_record` receives the shared `Config`, normalizes `record.doi`, and retains malformed original input in `record.raw_doi`.

### `duplicates.py`
`normalize_title` performs accent removal → casefolding → HTML unescaping →
punctuation/symbol replacement → whitespace collapse → leading-article removal.
Empty titles are excluded from duplicate groups.

`find_duplicates` builds two `defaultdict(list)` groups (by title, by DOI) and reports only groups of two or more. A *conflict* is flagged when the same normalised title maps to different DOIs, or the same normalised DOI maps to different titles.

### `reports.py`
- `author_summary` merges common name variants, counts each author once per
  unique publication, and reports years, titles, source files, alternate names,
  collapsed duplicate-record counts, and records without authors.
- `year_summary` sorts valid years ascending and appends `"Unknown/Invalid"` last.
- `incomplete_report` computes a **completeness score** as the fraction of the six core fields (title, authors, year, doi, keywords, abstract) that are present and valid.
- `export_csv` joins list fields with `" | "` and truncates abstracts to 300 characters to keep the file readable. Author counts are exported separately.
- `export_json` serialises the full report dict with `json.dump(..., ensure_ascii=False)` so accented characters are preserved.

---

## Running the Tests

```bash
python -m unittest discover -s tests -v
```

**86 tests** across 11 test classes:

| Class | What it covers |
|---|---|
| `TestSplitAuthors` | Semicolon, `and`, `&`, newline delimiters; "Last, First" preservation; deduplication |
| `TestIsValidYear` | Boundary years 1900/2000, 5-digit strings, alpha strings, range violations |
| `TestFindDoi` | URL form, `doi:` prefix, bare DOI, embedded-in-text, trailing punctuation |
| `TestNormalizeTitle` | Accents, entities, punctuation, case, whitespace, leading articles |
| `TestNormalizeDoi` | DOI prefixes, wrappers, URL decoding, invalid values |
| `TestYearConfig` | Default/custom ranges, validation, CLI precedence |
| `TestAuthorSummary` | Name merges, multi-author records, duplicate publications |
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
| `paper_13_title_normalization.txt` | Title case, punctuation, accent, hyphen, and whitespace variants |
| `paper_14_doi_forms.txt` | Four prefixed DOI forms and repeated/variant author names |
| `paper_15_custom_year_range.txt` | Years 1850 and 2030 for custom-range checks |

---

## Output Files

`--format csv` and `--format all` write the CSV files; `--format json` and
`--format all` write the JSON report:

| File | Contents |
|---|---|
| `reports/records.csv` | One row per record: all fields + completeness % + issues |
| `reports/author_publication_counts.csv` | Per-author counts, years, titles, source files, and merged names |
| `reports/report.json` | Full report: summary stats, author breakdown, year counts, incomplete list, duplicate groups, all records |

---

## Design Constraints

- **Standard library only** — `re`, `html`, `html.parser`, `csv`, `json`, `argparse`, `logging`, `collections`, `dataclasses`, `unittest`.
- **No silent failures** — every record's parsing is wrapped in `try/except`; errors are logged and a minimal error record is added so the final count is always accurate.
- **No mutation of original content** — `validate_record` appends to `issues` and normalises `doi` in-place (both are explicitly owned by the record), but never modifies `title`, `authors`, `year`, `keywords`, or `abstract`.
- **Python 3.10+** — uses `str | None` union syntax in type hints (PEP 604).
