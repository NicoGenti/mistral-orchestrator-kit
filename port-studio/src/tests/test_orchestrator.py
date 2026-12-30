import unittest

from workflows.orchestrator import _parse_code_blocks


class ParseCodeBlocksTests(unittest.TestCase):
    def test_simple_file_block_remains_supported(self):
        text = "```utils/temperature.py\ndef celsius_to_fahrenheit(c):\n    return c * 9 / 5 + 32\n```"

        self.assertEqual(
            _parse_code_blocks(text),
            [{
                "path": "utils/temperature.py",
                "content": "def celsius_to_fahrenheit(c):\n    return c * 9 / 5 + 32\n",
            }],
        )

    def test_outer_fence_preserves_nested_markdown_fences(self):
        text = (
            "````README.md\n"
            "## Come testare\n\n"
            "Per eseguire i test, utilizza il seguente comando:\n"
            "```bash\n"
            "python -m unittest discover -s tests -v\n"
            "```\n"
            "````"
        )

        self.assertEqual(
            _parse_code_blocks(text),
            [{
                "path": "README.md",
                "content": (
                    "## Come testare\n\n"
                    "Per eseguire i test, utilizza il seguente comando:\n"
                    "```bash\n"
                    "python -m unittest discover -s tests -v\n"
                    "```\n"
                ),
            }],
        )

    def test_legacy_outer_fence_preserves_nested_fences_before_next_file(self):
        text = (
            "```README.md\n"
            "# Test\n\n"
            "```bash\n"
            "python -m unittest discover -s tests -v\n"
            "```\n"
            "```\n"
            "```utils/temperature.py\n"
            "def celsius_to_fahrenheit(c):\n"
            "    return c * 9 / 5 + 32\n"
            "```"
        )

        self.assertEqual(
            _parse_code_blocks(text),
            [
                {
                    "path": "README.md",
                    "content": (
                        "# Test\n\n"
                        "```bash\n"
                        "python -m unittest discover -s tests -v\n"
                        "```\n"
                    ),
                },
                {
                    "path": "utils/temperature.py",
                    "content": (
                        "def celsius_to_fahrenheit(c):\n"
                        "    return c * 9 / 5 + 32\n"
                    ),
                },
            ],
        )

    def test_simple_file_block_ignores_trailing_prose_and_fences(self):
        text = (
            "```tests/test_temperature.py\n"
            "import unittest\n"
            "```\n"
            "The verification command is:\n"
            "```bash\n"
            "python -m unittest discover -s tests -v\n"
            "```"
        )

        self.assertEqual(
            _parse_code_blocks(text),
            [{"path": "tests/test_temperature.py", "content": "import unittest\n"}],
        )


if __name__ == "__main__":
    unittest.main()
