"""
test_extractor.py
-----------------
Unit and integration tests for the paper_metadata_extractor package.

Run with::

    python -m pytest tests/ -v
    # or
    python -m unittest discover -s tests -v

Coverage:
* split_authors         – semicolon, " and ", "&", "Last, First" preservation
* is_valid_year         – boundary values, bad formats, range violations
* find_doi              – URL form, doi: prefix, bare DOI, trailing punctuation
* normalize_title       – punctuation, case, leading articles
* find_duplicates       – title groups, DOI groups, conflict flags
* end-to-end            – full pipeline over sample_data/
"""

from __future__ import annotations

import os
import sys
import unittest

# Ensure the project root is importable regardless of how tests are invoked.
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from extractor.parser import split_authors, split_keywords, clean
from extractor.validators import is_valid_year, find_doi, extract_year, validate_record
from extractor.duplicates import normalize_title, find_duplicates
from extractor.models import PaperRecord
from extractor.loader import load_records
from extractor.parser import parse_record
from main import run_pipeline


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_record(**kwargs) -> PaperRecord:
    """Build a minimal PaperRecord with sane defaults."""
    defaults = dict(
        source_file="test.txt",
        title="Test Paper",
        authors=["Smith, John"],
        year="2021",
        doi="10.1000/test.001",
        keywords=["AI"],
        abstract="An abstract.",
        issues=[],
    )
    defaults.update(kwargs)
    return PaperRecord(**defaults)


# ---------------------------------------------------------------------------
# split_authors
# ---------------------------------------------------------------------------

class TestSplitAuthors(unittest.TestCase):
    """Tests for extractor.parser.split_authors."""

    def test_semicolon_delimiter(self):
        result = split_authors("Smith, John; Doe, Jane; Lee, Amy")
        self.assertEqual(result, ["Smith, John", "Doe, Jane", "Lee, Amy"])

    def test_and_keyword_delimiter(self):
        result = split_authors("Devlin, Jacob and Chang, Ming-Wei and Lee, Kenton")
        self.assertEqual(result, ["Devlin, Jacob", "Chang, Ming-Wei", "Lee, Kenton"])

    def test_ampersand_delimiter(self):
        result = split_authors("Brown, Tom & Mann, Ben & Ryder, Nick")
        self.assertEqual(result, ["Brown, Tom", "Mann, Ben", "Ryder, Nick"])

    def test_last_first_preserved(self):
        """A single "Last, First" entry must not be split on the comma."""
        result = split_authors("Vaswani, Ashish")
        self.assertEqual(result, ["Vaswani, Ashish"])

    def test_mixed_last_first_and_semicolons(self):
        result = split_authors("Hoffmann, Jordan; Borgeaud, Sebastian; Mensch, Arthur")
        self.assertEqual(len(result), 3)
        self.assertIn("Hoffmann, Jordan", result)
        self.assertIn("Borgeaud, Sebastian", result)
        self.assertIn("Mensch, Arthur", result)

    def test_five_plus_authors(self):
        raw = ("Srivastava, Nitish; Hinton, Geoffrey; Krizhevsky, Alex; "
               "Sutskever, Ilya; Salakhutdinov, Ruslan")
        result = split_authors(raw)
        self.assertEqual(len(result), 5)

    def test_empty_string(self):
        self.assertEqual(split_authors(""), [])

    def test_none_input(self):
        self.assertEqual(split_authors(None), [])

    def test_newline_delimiter(self):
        result = split_authors("Smith, John\nDoe, Jane")
        self.assertEqual(len(result), 2)

    def test_deduplication(self):
        result = split_authors("Smith, John; Smith, John")
        self.assertEqual(result, ["Smith, John"])


# ---------------------------------------------------------------------------
# is_valid_year
# ---------------------------------------------------------------------------

class TestIsValidYear(unittest.TestCase):
    """Tests for extractor.validators.is_valid_year."""

    def test_valid_year(self):
        self.assertTrue(is_valid_year("2021"))

    def test_valid_year_1900(self):
        self.assertTrue(is_valid_year("1900"))

    def test_valid_year_1990(self):
        self.assertTrue(is_valid_year("1990"))

    def test_valid_year_2000(self):
        self.assertTrue(is_valid_year("2000"))

    def test_rejects_too_long(self):
        """'20211' has 5 digits and must be rejected."""
        self.assertFalse(is_valid_year("20211"))

    def test_rejects_two_digit(self):
        self.assertFalse(is_valid_year("21"))

    def test_rejects_alpha(self):
        self.assertFalse(is_valid_year("abcd"))

    def test_rejects_too_old(self):
        """1850 is below the default min_year of 1900."""
        self.assertFalse(is_valid_year("1850"))

    def test_rejects_far_future(self):
        """2099 should be beyond max_year (current_year + 1)."""
        self.assertFalse(is_valid_year("2099"))

    def test_rejects_empty_string(self):
        self.assertFalse(is_valid_year(""))

    def test_rejects_none(self):
        self.assertFalse(is_valid_year(None))

    def test_custom_min_year(self):
        self.assertFalse(is_valid_year("1950", min_year=1960))

    def test_custom_max_year(self):
        self.assertFalse(is_valid_year("2025", max_year=2020))


# ---------------------------------------------------------------------------
# find_doi
# ---------------------------------------------------------------------------

class TestFindDoi(unittest.TestCase):
    """Tests for extractor.validators.find_doi."""

    def test_bare_doi(self):
        self.assertEqual(find_doi("10.1000/xyz123"), "10.1000/xyz123")

    def test_doi_prefix(self):
        self.assertEqual(find_doi("doi:10.1000/ABC.123"), "10.1000/abc.123")

    def test_https_doi_org(self):
        result = find_doi("https://doi.org/10.1000/ABC.123")
        self.assertEqual(result, "10.1000/abc.123")

    def test_http_dx_doi_org(self):
        result = find_doi("http://dx.doi.org/10.1000/ABC.123")
        self.assertEqual(result, "10.1000/abc.123")

    def test_lowercases_result(self):
        result = find_doi("10.4321/UPPER.CASE")
        self.assertEqual(result, "10.4321/upper.case")

    def test_strips_trailing_period(self):
        result = find_doi("10.1000/test.001.")
        self.assertEqual(result, "10.1000/test.001")

    def test_embedded_in_text(self):
        result = find_doi("See doi:10.1038/nature14539 for details.")
        self.assertEqual(result, "10.1038/nature14539")

    def test_none_input(self):
        self.assertIsNone(find_doi(None))

    def test_empty_string(self):
        self.assertIsNone(find_doi(""))

    def test_no_doi_present(self):
        self.assertIsNone(find_doi("no doi here at all"))

    def test_citation_doi_field(self):
        """DOI exactly as it appears in a meta tag content attribute."""
        result = find_doi("10.48550/arXiv.1706.03762")
        self.assertEqual(result, "10.48550/arxiv.1706.03762")


# ---------------------------------------------------------------------------
# normalize_title
# ---------------------------------------------------------------------------

class TestNormalizeTitle(unittest.TestCase):
    """Tests for extractor.duplicates.normalize_title."""

    def test_lowercases(self):
        self.assertEqual(normalize_title("DEEP LEARNING"), "deep learning")

    def test_strips_punctuation(self):
        self.assertEqual(normalize_title("Deep Learning!"), "deep learning")

    def test_collapses_whitespace(self):
        self.assertEqual(normalize_title("Deep  Learning"), "deep learning")

    def test_strips_leading_the(self):
        self.assertEqual(normalize_title("The Art of War"), "art of war")

    def test_strips_leading_a(self):
        self.assertEqual(normalize_title("A New Hope"), "new hope")

    def test_strips_leading_an(self):
        self.assertEqual(normalize_title("An Introduction to AI"), "introduction to ai")

    def test_duplicate_case_punctuation(self):
        """Core duplicate-detection scenario: same title, different case/punct."""
        t1 = normalize_title("Deep Learning for NLP!")
        t2 = normalize_title("DEEP LEARNING FOR NLP!")
        self.assertEqual(t1, t2)

    def test_none_input(self):
        self.assertIsNone(normalize_title(None))

    def test_empty_string(self):
        self.assertIsNone(normalize_title(""))


# ---------------------------------------------------------------------------
# find_duplicates
# ---------------------------------------------------------------------------

class TestFindDuplicates(unittest.TestCase):
    """Tests for extractor.duplicates.find_duplicates."""

    def _make_records(self):
        """Create a set of records with known duplicate patterns."""
        r1 = _make_record(
            source_file="paper_a.html",
            title="Deep Learning for NLP!",
            doi="10.1145/1390156.1390177",
        )
        r2 = _make_record(
            source_file="paper_b.txt",
            title="DEEP LEARNING FOR NLP!",
            doi="10.9999/different.456",
        )
        r3 = _make_record(
            source_file="paper_c.html",
            title="Generative Adversarial Networks",
            doi="10.1000/abc.123",
        )
        r4 = _make_record(
            source_file="paper_d.txt",
            title="GAN: A Different Title",
            doi="10.1000/abc.123",    # same DOI as r3
        )
        r5 = _make_record(
            source_file="paper_e.html",
            title="Completely Unique Paper",
            doi="10.5555/unique.999",
        )
        return [r1, r2, r3, r4, r5]

    def test_title_group_detected(self):
        records = self._make_records()
        result = find_duplicates(records)
        self.assertEqual(len(result["by_title"]), 1)

    def test_doi_group_detected(self):
        records = self._make_records()
        result = find_duplicates(records)
        self.assertEqual(len(result["by_doi"]), 1)

    def test_title_conflict_flagged(self):
        """Same normalised title but different DOIs → conflict=True."""
        records = self._make_records()
        result = find_duplicates(records)
        title_grp = result["by_title"][0]
        self.assertTrue(title_grp["conflict"])

    def test_doi_conflict_flagged(self):
        """Same DOI but different titles → conflict=True."""
        records = self._make_records()
        result = find_duplicates(records)
        doi_grp = result["by_doi"][0]
        self.assertTrue(doi_grp["conflict"])

    def test_issues_annotated(self):
        """find_duplicates should append issue strings to affected records."""
        records = self._make_records()
        find_duplicates(records)
        # r1 and r2 share a normalised title.
        issue_texts_r1 = " ".join(records[0].issues)
        self.assertIn("Duplicate title", issue_texts_r1)

    def test_unique_record_not_annotated(self):
        """A truly unique record should receive no duplicate issue."""
        records = self._make_records()
        find_duplicates(records)
        unique = records[4]  # paper_e – unique title and DOI
        dup_issues = [i for i in unique.issues if "Duplicate" in i]
        self.assertEqual(dup_issues, [])

    def test_no_duplicates_empty_list(self):
        result = find_duplicates([])
        self.assertEqual(result["by_title"], [])
        self.assertEqual(result["by_doi"], [])

    def test_none_title_ignored(self):
        """Records with None title must not form spurious groups."""
        r1 = _make_record(source_file="a.txt", title=None, doi="10.1/a")
        r2 = _make_record(source_file="b.txt", title=None, doi="10.1/b")
        result = find_duplicates([r1, r2])
        self.assertEqual(result["by_title"], [])


# ---------------------------------------------------------------------------
# split_keywords
# ---------------------------------------------------------------------------

class TestSplitKeywords(unittest.TestCase):
    """Tests for extractor.parser.split_keywords."""

    def test_comma_split(self):
        self.assertEqual(split_keywords("AI, ML, NLP"), ["AI", "ML", "NLP"])

    def test_semicolon_split(self):
        self.assertEqual(split_keywords("AI; ML; NLP"), ["AI", "ML", "NLP"])

    def test_pipe_split(self):
        self.assertEqual(split_keywords("AI|ML|NLP"), ["AI", "ML", "NLP"])

    def test_deduplication(self):
        result = split_keywords("AI, ai, AI")
        self.assertEqual(len(result), 1)

    def test_empty(self):
        self.assertEqual(split_keywords(""), [])

    def test_none(self):
        self.assertEqual(split_keywords(None), [])


# ---------------------------------------------------------------------------
# extract_year
# ---------------------------------------------------------------------------

class TestExtractYear(unittest.TestCase):
    """Tests for extractor.validators.extract_year."""

    def test_bare_year(self):
        self.assertEqual(extract_year("2021"), "2021")

    def test_date_string(self):
        self.assertEqual(extract_year("March 12, 2021"), "2021")

    def test_iso_date(self):
        self.assertEqual(extract_year("2021/03/12"), "2021")

    def test_does_not_match_five_digits(self):
        """'20211' has no word-bounded 4-digit token."""
        self.assertIsNone(extract_year("20211"))

    def test_none_input(self):
        self.assertIsNone(extract_year(None))


# ---------------------------------------------------------------------------
# End-to-end integration test over sample_data/
# ---------------------------------------------------------------------------

class TestEndToEnd(unittest.TestCase):
    """Full pipeline run over the sample_data/ directory."""

    _SAMPLE_DIR = os.path.join(_PROJECT_ROOT, "sample_data")

    @classmethod
    def setUpClass(cls):
        """Run the pipeline once; share results across test methods."""
        if not os.path.isdir(cls._SAMPLE_DIR):
            raise unittest.SkipTest(
                f"sample_data/ not found at {cls._SAMPLE_DIR}"
            )
        cls.records, cls.duplicates = run_pipeline(cls._SAMPLE_DIR)

    def test_records_loaded(self):
        """Pipeline must produce at least one record."""
        self.assertGreater(len(self.records), 0)

    def test_expected_incomplete_count(self):
        """At least 5 records should be incomplete (missing fields / bad years)."""
        incomplete = [r for r in self.records if r.issues]
        self.assertGreaterEqual(
            len(incomplete),
            5,
            msg=f"Expected ≥5 incomplete records, got {len(incomplete)}",
        )

    def test_duplicate_groups_detected(self):
        """At least 2 duplicate groups (1 by title, 1 by DOI) should be found."""
        total_groups = (
            len(self.duplicates.get("by_title", []))
            + len(self.duplicates.get("by_doi", []))
        )
        self.assertGreaterEqual(
            total_groups,
            2,
            msg=f"Expected ≥2 duplicate groups, got {total_groups}",
        )

    def test_title_duplicate_group_has_conflict(self):
        """paper_06 and paper_07 share a normalised title but differ in DOI."""
        title_groups = self.duplicates.get("by_title", [])
        conflicts = [g for g in title_groups if g["conflict"]]
        self.assertGreater(len(conflicts), 0, "Expected at least one title conflict")

    def test_doi_duplicate_group_detected(self):
        """paper_08 and paper_09 share DOI 10.1000/abc.123."""
        doi_groups = self.duplicates.get("by_doi", [])
        self.assertGreater(len(doi_groups), 0, "Expected at least one DOI duplicate group")

    def test_invalid_years_flagged(self):
        """Records with '20211', 'abcd', '1850' must have an Invalid year issue."""
        year_issues = [
            r for r in self.records
            if any("Invalid year" in i or "Missing year" in i for i in r.issues)
        ]
        self.assertGreaterEqual(len(year_issues), 3)

    def test_missing_doi_flagged(self):
        """paper_04 and paper_11 have no DOI; at least 1 record should flag it."""
        missing_doi = [
            r for r in self.records if any("Missing DOI" in i for i in r.issues)
        ]
        self.assertGreaterEqual(len(missing_doi), 1)

    def test_html_entities_unescaped(self):
        """paper_10 uses HTML entities; title/abstract should contain real chars."""
        entity_records = [
            r for r in self.records
            if r.source_file and "paper_10" in r.source_file
        ]
        self.assertTrue(entity_records, "paper_10 record not found")
        title = entity_records[0].title or ""
        # After unescaping, should contain real accented/special chars, not &eacute;
        self.assertNotIn("&eacute;", title)
        self.assertNotIn("&amp;", title)

    def test_garbled_file_handled_gracefully(self):
        """paper_12 (garbled) must not crash the pipeline."""
        # The pipeline should still return results for other files.
        self.assertGreater(len(self.records), 1)

    def test_fully_valid_record_has_no_issues(self):
        """paper_01 should be the fully valid record with zero issues."""
        valid = [
            r for r in self.records
            if r.source_file and "paper_01" in r.source_file
        ]
        self.assertTrue(valid, "paper_01 record not found")
        self.assertEqual(
            valid[0].issues,
            [],
            msg=f"paper_01 should have no issues but got: {valid[0].issues}",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
