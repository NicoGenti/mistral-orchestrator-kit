import unittest

from workflows.orchestrator import (
    _card_section,
    _path_in_scope,
    _safe_output_path,
    _scope_patterns,
)


CARD_H2 = (
    "## Goal\nAdd comune pages\n"
    "## Scope\n"
    "- src/percorsi.js\n"
    "- src/pagine/\n"
    "- pages/comune/[slug].js\n"
    "## Safety\nNone\n"
)

CARD_H1 = CARD_H2.replace("## ", "# ")


class CardSectionTests(unittest.TestCase):
    def test_h2_scope_section_is_parsed(self):
        self.assertIn("src/percorsi.js", _card_section(CARD_H2, "Scope"))

    def test_h1_scope_section_is_parsed(self):
        self.assertIn("src/percorsi.js", _card_section(CARD_H1, "Scope"))

    def test_missing_section_returns_empty(self):
        self.assertEqual(_card_section(CARD_H2, "Outputs"), "")


class ScopePatternsTests(unittest.TestCase):
    def test_patterns_from_h1_card(self):
        self.assertEqual(
            _scope_patterns(CARD_H1),
            ["src/percorsi.js", "src/pagine/", "pages/comune/[slug].js"],
        )

    def test_patterns_from_h2_card(self):
        self.assertEqual(
            _scope_patterns(CARD_H2),
            ["src/percorsi.js", "src/pagine/", "pages/comune/[slug].js"],
        )

    def test_annotated_lines_are_skipped(self):
        card = "## Scope\n- src/app.js (new)\n- src/other.js\n"
        self.assertEqual(_scope_patterns(card), ["src/other.js"])


class PathInScopeTests(unittest.TestCase):
    def test_literal_bracket_path_matches_itself(self):
        self.assertTrue(
            _path_in_scope("pages/comune/[slug].js", ["pages/comune/[slug].js"])
        )

    def test_directory_prefix_allows_new_files(self):
        self.assertTrue(
            _path_in_scope("src/pagine/PaginaComune.jsx", ["src/pagine/"])
        )

    def test_glob_still_works(self):
        self.assertTrue(_path_in_scope("tests/test_a.py", ["tests/*.py"]))

    def test_outside_path_rejected(self):
        self.assertFalse(_path_in_scope("src/other.py", ["src/pagine/"]))

    def test_different_bracket_path_rejected(self):
        self.assertFalse(
            _path_in_scope("pages/comune/perugia.js", ["pages/comune/[slug].js"])
        )

    def test_brackets_stay_literal_inside_mixed_globs(self):
        pattern = ["pages/*/[slug].js"]
        self.assertTrue(_path_in_scope("pages/comune/[slug].js", pattern))
        self.assertFalse(_path_in_scope("pages/comune/perugia.js", pattern))
        self.assertFalse(_path_in_scope("pages/comune/s.js", pattern))

    def test_question_mark_is_the_only_single_character_operator(self):
        self.assertTrue(_path_in_scope("src/a1.py", ["src/a?.py"]))
        self.assertFalse(_path_in_scope("src/a10.py", ["src/a?.py"]))


class SafeOutputPathTests(unittest.TestCase):
    def test_only_canonical_relative_file_paths_are_accepted(self):
        self.assertTrue(_safe_output_path("src/app.py"))
        for path in (
            "./src/app.py", "src//app.py", "src/./app.py", "src/app.py/",
            "../src/app.py", "/src/app.py", "src\\app.py", ".",
        ):
            with self.subTest(path=path):
                self.assertFalse(_safe_output_path(path))


if __name__ == "__main__":
    unittest.main()
