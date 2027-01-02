import unittest
from unittest.mock import patch

import workflows.orchestrator as orchestrator

TARGET_REPO = "NicoGenti/mistral-kit-test"
CARD = """## Goal
Targeted edits
## Scope
src/
tests/
public/assets
plan/in-progress/plan-test.md
"""


def edit(search, replacement):
    return (
        "<<<<<<< SEARCH\n"
        + search
        + "=======\n"
        + replacement
        + ">>>>>>> REPLACE\n"
    )


class FakeRepo:
    def __init__(self, files=None, directories=(), binary=()):
        self.files = dict(files or {})
        self.directories = set(directories)
        self.binary = set(binary)
        self.writes = []

    def read(self, path, ref="main"):
        if path == "plan/in-progress/plan-test.md" and ref == "main":
            return CARD
        return self.files.get(path)

    def read_entry(self, path, ref="main"):
        if path in self.directories:
            return ("directory", None)
        if path in self.binary:
            raise UnicodeDecodeError("utf-8", b"\x89PNG", 0, 1, "invalid")
        if path in self.files:
            return ("file", self.files[path])
        return ("missing", None)

    def write(self, path, content, message, branch="main"):
        self.writes.append((path, content, message, branch))
        self.files[path] = content


class TargetedEditTests(unittest.IsolatedAsyncioTestCase):
    async def apply(self, repo, outputs, targeted=True, branch="kit/plan-test"):
        with patch.object(orchestrator, "_repo", return_value=repo):
            return await orchestrator.apply_files(
                {"slug": "plan-test"},
                outputs,
                "kit: targeted test",
                TARGET_REPO,
                branch=branch,
                targeted=targeted,
            )

    async def test_targeted_edit_preserves_unrelated_regex_and_text(self):
        original = 'VALUE = 0\nREGEX = r"[0-9]+"\nKEEP = "unchanged"\n'
        repo = FakeRepo({"src/app.py": original})

        result = await self.apply(repo, [{
            "path": "src/app.py",
            "content": edit("VALUE = 0\n", "VALUE = 1\n"),
        }])

        self.assertEqual(result["status"], "ok")
        self.assertEqual(
            repo.writes[0][1],
            'VALUE = 1\nREGEX = r"[0-9]+"\nKEEP = "unchanged"\n',
        )
        self.assertEqual(repo.writes[0][3], "kit/plan-test")

    async def test_missing_search_rejects_before_writes(self):
        repo = FakeRepo({"src/app.py": "VALUE = 0\n"})

        result = await self.apply(repo, [{
            "path": "src/app.py",
            "content": edit("MISSING\n", "VALUE = 1\n"),
        }])

        self.assertEqual(result["status"], "error")
        self.assertIn("not found", result["error"])
        self.assertEqual(repo.writes, [])

    async def test_ambiguous_search_rejects_before_writes(self):
        repo = FakeRepo({"src/app.py": "VALUE = 0\nVALUE = 0\n"})

        result = await self.apply(repo, [{
            "path": "src/app.py",
            "content": edit("VALUE = 0\n", "VALUE = 1\n"),
        }])

        self.assertEqual(result["status"], "error")
        self.assertIn("ambiguous", result["error"])
        self.assertEqual(repo.writes, [])

    async def test_malformed_block_rejects_before_writes(self):
        repo = FakeRepo({"src/app.py": "VALUE = 0\n"})

        result = await self.apply(repo, [{
            "path": "src/app.py",
            "content": "<<<<<<< SEARCH\nVALUE = 0\n=======\nVALUE = 1\n",
        }])

        self.assertEqual(result["status"], "error")
        self.assertIn("malformed", result["error"])
        self.assertEqual(repo.writes, [])

    async def test_complete_file_developer_output_is_rejected(self):
        repo = FakeRepo({"src/app.py": "VALUE = 0\n"})

        result = await self.apply(repo, [{
            "path": "src/app.py", "content": "VALUE = 1\n"
        }])

        self.assertEqual(result["status"], "error")
        self.assertIn("complete-file", result["error"])
        self.assertEqual(repo.writes, [])

    async def test_multiple_edits_are_ordered_and_write_once(self):
        repo = FakeRepo({"src/app.py": "VALUE = 0\n"})

        result = await self.apply(repo, [
            {
                "path": "src/app.py",
                "content": edit("VALUE = 0\n", "VALUE = 1\n"),
            },
            {
                "path": "src/app.py",
                "content": edit("VALUE = 1\n", "VALUE = 2\n"),
            },
        ])

        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(repo.writes), 1)
        self.assertEqual(repo.writes[0][1], "VALUE = 2\n")

    async def test_all_blocks_are_validated_before_any_write(self):
        repo = FakeRepo({"src/app.py": "VALUE = 0\n", "src/other.py": "OLD\n"})

        result = await self.apply(repo, [
            {
                "path": "src/app.py",
                "content": edit("VALUE = 0\n", "VALUE = 1\n"),
            },
            {
                "path": "src/other.py",
                "content": edit("MISSING\n", "NEW\n"),
            },
        ])

        self.assertEqual(result["status"], "error")
        self.assertEqual(repo.writes, [])

    async def test_noop_edit_is_rejected_before_writes(self):
        repo = FakeRepo({"src/app.py": "VALUE = 0\n"})

        result = await self.apply(repo, [{
            "path": "src/app.py",
            "content": edit("VALUE = 0\n", "VALUE = 0\n"),
        }])

        self.assertEqual(result["status"], "error")
        self.assertIn("no change", result["error"])
        self.assertEqual(repo.writes, [])

    async def test_net_noop_across_ordered_edits_is_rejected(self):
        repo = FakeRepo({"src/app.py": "VALUE = 0\n"})

        result = await self.apply(repo, [{
            "path": "src/app.py",
            "content": (
                edit("VALUE = 0\n", "VALUE = 1\n")
                + edit("VALUE = 1\n", "VALUE = 0\n")
            ),
        }])

        self.assertEqual(result["status"], "error")
        self.assertIn("no change", result["error"])
        self.assertEqual(repo.writes, [])

    async def test_empty_search_creates_new_file(self):
        repo = FakeRepo()

        result = await self.apply(repo, [{
            "path": "src/new.py",
            "content": edit("", "VALUE = 1\n"),
        }])

        self.assertEqual(result["status"], "ok")
        self.assertEqual(repo.writes[0][1], "VALUE = 1\n")

    async def test_empty_search_rejects_nonempty_file(self):
        repo = FakeRepo({"src/app.py": "VALUE = 0\n"})

        result = await self.apply(repo, [{
            "path": "src/app.py",
            "content": edit("", "VALUE = 1\n"),
        }])

        self.assertEqual(result["status"], "error")
        self.assertIn("new or empty", result["error"])
        self.assertEqual(repo.writes, [])

    async def test_empty_search_updates_empty_file(self):
        repo = FakeRepo({"src/empty.py": ""})

        result = await self.apply(repo, [{
            "path": "src/empty.py",
            "content": edit("", "VALUE = 1\n"),
        }])

        self.assertEqual(result["status"], "ok")
        self.assertEqual(repo.writes[0][1], "VALUE = 1\n")

    async def test_binary_and_directory_entries_are_rejected(self):
        for path, repo in (
            ("src/image.png", FakeRepo(binary={"src/image.png"})),
            ("public/assets", FakeRepo(directories={"public/assets"})),
        ):
            with self.subTest(path=path):
                result = await self.apply(repo, [{
                    "path": path, "content": "replacement\n"
                }], targeted=False)
                self.assertEqual(result["status"], "error")
                self.assertEqual(repo.writes, [])

    async def test_main_only_output_and_main_branch_are_rejected(self):
        repo = FakeRepo()
        main_only = await self.apply(repo, [{
            "path": "plan/in-progress/plan-test.md", "content": "changed\n"
        }], targeted=False)
        self.assertEqual(main_only["status"], "error")
        self.assertIn("main-only", main_only["error"])

        for branch in ("main", "kit/other", "kit/../main"):
            with self.subTest(branch=branch):
                rejected = await self.apply(repo, [{
                    "path": "src/app.py", "content": "VALUE = 1\n"
                }], targeted=False, branch=branch)
                self.assertEqual(rejected["status"], "error")
                self.assertIn("kit/<slug>", rejected["error"])
        self.assertEqual(repo.writes, [])

    async def test_complete_file_transport_remains_available_for_tests(self):
        repo = FakeRepo({"tests/test_app.py": "OLD = True\n"})

        result = await self.apply(repo, [{
            "path": "tests/test_app.py", "content": "import unittest\n"
        }], targeted=False)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(repo.writes[0][1], "import unittest\n")


if __name__ == "__main__":
    unittest.main()
