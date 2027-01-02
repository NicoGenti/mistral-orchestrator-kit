import unittest
from unittest.mock import patch

import workflows.orchestrator as orchestrator

TARGET_REPO = "NicoGenti/mistral-kit-test"


class FakeRepo:
    def __init__(self):
        self.files = {
            "README.md": "# Real project\nUse the documented framework.\n",
            ".github/workflows/ci.yml": b"\x89PNG",
            "src/app.py": "FIRST = 1\nSECOND = 2\n",
            "src/other.py": "OTHER = True\n",
            "public/logo.png": b"\x89PNG",
        }

    def list_files(self, ref="main"):
        return list(self.files)

    def read_entry(self, path, ref="main"):
        content = self.files.get(path)
        if content is None:
            return ("missing", None)
        if isinstance(content, bytes):
            raise UnicodeDecodeError("utf-8", content, 0, 1, "invalid")
        return ("file", content)

    def read(self, path, ref="main"):
        return self.read_entry(path, ref=ref)[1]


class FakeSpecialist:
    answer = ""
    prompts = []

    def __init__(self, agent_id, tier, repo):
        self.agent_id = agent_id

    def ask(self, prompt, json_mode=False):
        type(self).prompts.append(prompt)
        return type(self).answer


class ExplorerGroundingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        FakeSpecialist.prompts = []

    async def test_explorer_receives_tree_evidence_and_validates_lines(self):
        FakeSpecialist.answer = "src/app.py:1-2: grounded finding"
        with patch.object(orchestrator, "_repo", return_value=FakeRepo()), patch.object(
            orchestrator, "Specialist", FakeSpecialist
        ):
            result = await orchestrator.explore({"goal": "inspect"}, TARGET_REPO)

        self.assertEqual(result["status"], "ok")
        prompt = FakeSpecialist.prompts[0]
        self.assertIn("src/app.py", prompt)
        self.assertIn("Use the documented framework.", prompt)
        self.assertIn(".github/workflows/ci.yml (binary)", prompt)
        self.assertIn("Grounding:", prompt)

    async def test_invented_finding_path_is_rejected(self):
        FakeSpecialist.answer = "src/invented.py: invented finding"
        with patch.object(orchestrator, "_repo", return_value=FakeRepo()), patch.object(
            orchestrator, "Specialist", FakeSpecialist
        ):
            result = await orchestrator.explore({}, TARGET_REPO)

        self.assertEqual(result["status"], "error")
        self.assertIn("unknown file", result["error"])

    async def test_invalid_line_range_is_rejected(self):
        FakeSpecialist.answer = "src/app.py:99: invented line"
        with patch.object(orchestrator, "_repo", return_value=FakeRepo()), patch.object(
            orchestrator, "Specialist", FakeSpecialist
        ):
            result = await orchestrator.explore({}, TARGET_REPO)

        self.assertEqual(result["status"], "error")
        self.assertIn("invalid line range", result["error"])

    async def test_binary_line_range_is_rejected(self):
        FakeSpecialist.answer = ".github/workflows/ci.yml:1: binary line"
        with patch.object(orchestrator, "_repo", return_value=FakeRepo()), patch.object(
            orchestrator, "Specialist", FakeSpecialist
        ):
            result = await orchestrator.explore({}, TARGET_REPO)

        self.assertEqual(result["status"], "error")
        self.assertIn("binary file", result["error"])

    async def test_every_nonempty_finding_line_needs_a_citation(self):
        FakeSpecialist.answer = "src/app.py: valid\nunquoted prose"
        with patch.object(orchestrator, "_repo", return_value=FakeRepo()), patch.object(
            orchestrator, "Specialist", FakeSpecialist
        ):
            result = await orchestrator.explore({}, TARGET_REPO)

        self.assertEqual(result["status"], "error")
        self.assertIn("lacks a file citation", result["error"])

    async def test_evidence_errors_propagate(self):
        class BrokenRepo(FakeRepo):
            def read_entry(self, path, ref="main"):
                if path == "README.md":
                    raise RuntimeError("read failed")
                return super().read_entry(path, ref=ref)

        with patch.object(orchestrator, "_repo", return_value=BrokenRepo()):
            with self.assertRaisesRegex(RuntimeError, "read failed"):
                await orchestrator.explore({}, TARGET_REPO)


class PlannerGroundingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        FakeSpecialist.prompts = []

    async def test_planner_rejects_ungrounded_scope(self):
        FakeSpecialist.answer = (
            "## Goal\nTask\n## Scope\nsrc/invented.py\n## Test Plan\nRun tests\n"
        )
        with patch.object(orchestrator, "_repo", return_value=FakeRepo()), patch.object(
            orchestrator, "Specialist", FakeSpecialist
        ):
            result = await orchestrator.plan(
                {"slug": "plan-test"},
                {"status": "ok", "findings": "src/app.py: finding"},
                TARGET_REPO,
            )

        self.assertEqual(result["status"], "error")
        self.assertIn("not grounded", result["error"])

    async def test_planner_accepts_grounded_literal_glob_and_directory(self):
        FakeSpecialist.answer = (
            "## Goal\nTask\n## Scope\n"
            "src/app.py\nsrc/*.py\npublic/\n## Test Plan\nRun tests\n"
        )
        with patch.object(orchestrator, "_repo", return_value=FakeRepo()), patch.object(
            orchestrator, "Specialist", FakeSpecialist
        ):
            result = await orchestrator.plan(
                {"slug": "plan-test"},
                {"status": "ok", "findings": "src/app.py: finding"},
                TARGET_REPO,
            )

        self.assertEqual(result["status"], "ok")
        self.assertIn("Grounding:", FakeSpecialist.prompts[0])

    async def test_planner_propagates_explorer_error_without_repo_access(self):
        with patch.object(orchestrator, "_repo") as repo_factory:
            result = await orchestrator.plan(
                {"slug": "plan-test"},
                {"status": "error", "error": "explorer failed"},
                TARGET_REPO,
            )

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["error"], "explorer failed")
        repo_factory.assert_not_called()

    async def test_ungrounded_glob_and_directory_are_rejected(self):
        self.assertIn(
            "not grounded",
            orchestrator._scope_grounding_error(["src/*.js"], ["src/app.py"]),
        )
        self.assertIn(
            "not grounded",
            orchestrator._scope_grounding_error(["missing/"], ["src/app.py"]),
        )


if __name__ == "__main__":
    unittest.main()
