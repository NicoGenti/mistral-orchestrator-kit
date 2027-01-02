import unittest
from types import SimpleNamespace
from unittest.mock import patch

import workflows.orchestrator as orchestrator
from workflows.orchestrator import _parse_code_blocks

TARGET_REPO = "NicoGenti/mistral-kit-test"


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


class PullRequestActivityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.card = (
            "## Goal\nAdd conversion\n"
            "## Success Criteria\nCorrect conversion\n"
            "## Scope\nsrc/temperature.py\n"
            "## Test Plan\nRun unittest\n"
        )

    async def test_open_pull_request_uses_card_title_and_description(self):
        class FakeRepo:
            def __init__(self, card):
                self.card = card
                self.calls = []

            def read(self, path, ref="main"):
                return self.card if path.startswith("plan/") and ref == "main" else None

            def open_pull_request(self, branch, title, body, base="main"):
                self.calls.append((branch, title, body, base))
                return SimpleNamespace(
                    number=7,
                    head=SimpleNamespace(sha="branch-head"),
                    html_url="https://github.com/NicoGenti/mistral-kit-test/pull/7",
                )

        repo = FakeRepo(self.card)
        with patch.object(orchestrator, "_repo", return_value=repo):
            result = await orchestrator.open_pull_request(
                "plan-test", "kit/plan-test", TARGET_REPO
            )

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["number"], 7)
        self.assertEqual(result["head_sha"], "branch-head")
        self.assertEqual(
            repo.calls,
            [("kit/plan-test", "kit: Add conversion", self.card, "main")],
        )

    async def test_merge_pull_request_rejects_missing_gates(self):
        class FakeRepo:
            def __init__(self):
                self.calls = []

            def merge_pull_request(self, branch, expected_sha, base="main"):
                self.calls.append((branch, expected_sha, base))
                return {"merged": True, "sha": "merge-sha", "number": 7}

        repo = FakeRepo()
        with patch.object(orchestrator, "_repo", return_value=repo):
            result = await orchestrator.merge_pull_request(
                "plan-test",
                "kit/plan-test",
                TARGET_REPO,
                approved=False,
                reviewed_sha="branch-head",
                ci={"state": "success", "sha": "branch-head"},
            )

        self.assertEqual(result["status"], "error")
        self.assertEqual(repo.calls, [])

    async def test_merge_pull_request_merges_reviewed_green_head(self):
        class FakeRepo:
            def __init__(self):
                self.calls = []

            def merge_pull_request(self, branch, expected_sha, base="main"):
                self.calls.append((branch, expected_sha, base))
                return {"merged": True, "sha": "merge-sha", "number": 7}

        repo = FakeRepo()
        with patch.object(orchestrator, "_repo", return_value=repo):
            result = await orchestrator.merge_pull_request(
                "plan-test",
                "kit/plan-test",
                TARGET_REPO,
                approved=True,
                reviewed_sha="branch-head",
                ci={"state": "success", "sha": "branch-head"},
            )

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["sha"], "merge-sha")
        self.assertEqual(repo.calls, [("kit/plan-test", "branch-head", "main")])


class ImplementPhaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_implement_creates_branch_and_requests_minimal_edits(self):
        card = (
            "## Goal\nAdd conversion\n"
            "## Scope\nsrc/*.py\n"
            "## Test Plan\nRun unittest\n"
        )
        events = []
        prompts = []

        class FakeRepo:
            def ensure_branch(self, branch, base="main"):
                events.append(("ensure_branch", branch, base))

            def read(self, path, ref="main"):
                if path == "plan/in-progress/plan-test.md" and ref == "main":
                    return card
                if path == "src/temperature.py" and ref == "kit/plan-test":
                    return "VALUE = 0\n"
                return None

            def read_entry(self, path, ref="main"):
                content = self.read(path, ref=ref)
                return ("missing", None) if content is None else ("file", content)

            def list_files(self, ref="main"):
                return ["src/temperature.py"]

        class FakeSpecialist:
            def __init__(self, agent_id, tier, repo):
                self.agent_id = agent_id

            def ask(self, prompt, json_mode=False):
                events.append(("ask", self.agent_id))
                prompts.append(prompt)
                return (
                    "```src/temperature.py\n"
                    "<<<<<<< SEARCH\nVALUE = 0\n=======\nVALUE = 1\n"
                    ">>>>>>> REPLACE\n```"
                )

        with patch.object(orchestrator, "_repo", return_value=FakeRepo()), patch.object(
            orchestrator, "Specialist", FakeSpecialist
        ):
            result = await orchestrator.implement_phase(
                {"slug": "plan-test"},
                "round 1",
                "plan-test",
                TARGET_REPO,
                branch="kit/plan-test",
            )

        self.assertEqual(events[0], ("ensure_branch", "kit/plan-test", "main"))
        self.assertEqual(result["branch"], "kit/plan-test")
        self.assertIn("VALUE = 0", prompts[0])
        self.assertIn("minimal", prompts[0].lower())
        self.assertIn("Rewrite-Justification", prompts[0])
        self.assertIn("src/*.py", prompts[0])


class ApplyFilesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.card = (
            "## Goal\nAdd conversion\n"
            "## Success Criteria\nCorrect conversion\n"
            "## Scope\n"
            "src/*.py\n"
            "tests/test_temperature.py\n"
            "## Test Plan\nRun unittest\n"
        )

        class FakeRepo:
            def __init__(self, card):
                self.card = card
                self.writes = []

            def read(self, path, ref="main"):
                if path == "plan/in-progress/plan-test.md" and ref == "main":
                    return self.card
                return None

            def read_entry(self, path, ref="main"):
                return ("missing", None)

            def write(self, path, content, message, branch="main"):
                self.writes.append((path, content, message, branch))

        self.repo = FakeRepo(self.card)

    async def test_apply_files_rejects_out_of_scope_before_any_write(self):
        outputs = [
            {"path": "src/temperature.py", "content": "VALUE = 1\n"},
            {"path": "package.json", "content": "{}\n"},
        ]

        with patch.object(orchestrator, "_repo", return_value=self.repo):
            result = await orchestrator.apply_files(
                {"slug": "plan-test"},
                outputs,
                "kit: implement plan-test",
                TARGET_REPO,
                branch="kit/plan-test",
            )

        self.assertEqual(result["status"], "error")
        self.assertIn("package.json", result["error"])
        self.assertIn("Scope", result["error"])
        self.assertEqual(self.repo.writes, [])

    async def test_apply_files_accepts_scope_on_kit_branch(self):
        outputs = [
            {"path": "src/temperature.py", "content": "VALUE = 1\n"},
            {"path": "tests/test_temperature.py", "content": "import unittest\n"},
        ]

        with patch.object(orchestrator, "_repo", return_value=self.repo):
            result = await orchestrator.apply_files(
                {"slug": "plan-test"},
                outputs,
                "kit: implement plan-test",
                TARGET_REPO,
                branch="kit/plan-test",
            )

        self.assertEqual(result["status"], "ok")
        self.assertEqual(
            [write[3] for write in self.repo.writes],
            ["kit/plan-test", "kit/plan-test"],
        )

    async def test_memory_and_board_model_writes_are_rejected(self):
        outputs = [
            {"path": ".context/sessions/s/progress.md", "content": "progress\n"},
            {"path": "plan/in-progress/plan-test.md", "content": self.card},
        ]

        with patch.object(orchestrator, "_repo", return_value=self.repo):
            result = await orchestrator.apply_files(
                {"slug": "plan-test"},
                outputs,
                "kit: memory",
                TARGET_REPO,
                branch="kit/plan-test",
            )

        self.assertEqual(result["status"], "error")
        self.assertIn("main-only", result["error"])
        self.assertEqual(self.repo.writes, [])


if __name__ == "__main__":
    unittest.main()
