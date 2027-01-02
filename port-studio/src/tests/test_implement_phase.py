import unittest
from unittest.mock import patch

import workflows.orchestrator as orchestrator

TARGET_REPO = "NicoGenti/mistral-kit-test"

CARD = (
    "## Goal\nAdd comune pages\n"
    "## Scope\n"
    "src/percorsi.js\n"
    "public/\n"
    "## Test Plan\nRun tests\n"
)


class FakeRepo:
    def __init__(self):
        self.files = {
            "src/percorsi.js": "export const routes = []\n",
            "public/robots.txt": "User-agent: *\n",
        }

    def read(self, path, ref="main"):
        if path == "plan/in-progress/plan-test.md" and ref == "main":
            return CARD
        if path == "public/icon-512.png":
            raise UnicodeDecodeError("utf-8", b"\x89PNG", 0, 1, "invalid start byte")
        return self.files.get(path)

    def read_entry(self, path, ref="main"):
        content = self.read(path, ref=ref)
        return ("missing", None) if content is None else ("file", content)

    def ensure_branch(self, branch, base="main"):
        pass

    def list_files(self, ref="main"):
        return ["src/percorsi.js", "public/icon-512.png", "public/robots.txt"]


class FakeSpecialist:
    prompts = []

    def __init__(self, agent_id, tier, repo):
        pass

    def ask(self, prompt, json_mode=False):
        FakeSpecialist.prompts.append(prompt)
        return "implementation output"


class ImplementPhaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_binary_in_scope_files_are_skipped(self):
        FakeSpecialist.prompts = []
        with patch.object(orchestrator, "_repo", return_value=FakeRepo()), patch.object(
            orchestrator, "Specialist", FakeSpecialist
        ):
            result = await orchestrator.implement_phase(
                {}, "Phase 1", "plan-test", TARGET_REPO, branch="kit/plan-test"
            )

        self.assertEqual(result["implementation"], "implementation output")
        self.assertEqual(len(FakeSpecialist.prompts), 1)
        prompt = FakeSpecialist.prompts[0]
        self.assertIn("User-agent: *", prompt)
        self.assertIn("export const routes = []", prompt)
        self.assertIn("public/icon-512.png (binary)", prompt)
        self.assertNotIn('"public/icon-512.png":', prompt)

    async def test_missing_scope_still_rejected(self):
        class EmptyCardRepo(FakeRepo):
            def read(self, path, ref="main"):
                if path.startswith("plan/"):
                    return "## Goal\nNo scope here\n"
                return super().read(path, ref=ref)

        with patch.object(orchestrator, "_repo", return_value=EmptyCardRepo()):
            result = await orchestrator.implement_phase(
                {}, "Phase 1", "plan-test", TARGET_REPO, branch="kit/plan-test"
            )

        self.assertEqual(result["status"], "error")
        self.assertIn("Scope", result["error"])


    async def test_large_files_are_omitted_with_note(self):
        class LargeRepo(FakeRepo):
            def read(self, path, ref="main"):
                if path == "public/big.js":
                    return "x" * 25000
                return super().read(path, ref=ref)

            def list_files(self, ref="main"):
                return ["src/percorsi.js", "public/big.js", "public/robots.txt"]

        FakeSpecialist.prompts = []
        with patch.object(orchestrator, "_repo", return_value=LargeRepo()), patch.object(
            orchestrator, "Specialist", FakeSpecialist
        ):
            result = await orchestrator.implement_phase(
                {}, "Phase 1", "plan-test", TARGET_REPO, branch="kit/plan-test"
            )

        self.assertEqual(result["implementation"], "implementation output")
        prompt = FakeSpecialist.prompts[0]
        self.assertNotIn("x" * 25000, prompt)
        self.assertIn("public/big.js", prompt)
        self.assertIn("omitted", prompt)
        self.assertIn("User-agent: *", prompt)

    async def test_missing_and_directory_entries_are_named(self):
        class EntryRepo(FakeRepo):
            def read(self, path, ref="main"):
                if path.startswith("plan/"):
                    return "## Goal\nEntries\n## Scope\nsrc/missing.js\npublic/assets\n"
                return super().read(path, ref=ref)

            def read_entry(self, path, ref="main"):
                if path == "src/missing.js":
                    return ("missing", None)
                if path == "public/assets":
                    return ("directory", None)
                return super().read_entry(path, ref=ref)

        FakeSpecialist.prompts = []
        with patch.object(orchestrator, "_repo", return_value=EntryRepo()), patch.object(
            orchestrator, "Specialist", FakeSpecialist
        ):
            result = await orchestrator.implement_phase(
                {}, "Phase 1", "plan-test", TARGET_REPO, branch="kit/plan-test"
            )

        self.assertEqual(result["status"], "ok")
        prompt = FakeSpecialist.prompts[0]
        self.assertIn("src/missing.js (missing)", prompt)
        self.assertIn("public/assets (directory)", prompt)

    async def test_total_context_budget_omits_and_names_file(self):
        class TotalRepo(FakeRepo):
            def __init__(self):
                super().__init__()
                self.files = {
                    f"public/file{index}.js": "x" * 20000
                    for index in range(7)
                }

            def read(self, path, ref="main"):
                if path.startswith("plan/"):
                    return "## Goal\nBudget\n## Scope\npublic/\n"
                return self.files.get(path)

            def list_files(self, ref="main"):
                return list(self.files)

        FakeSpecialist.prompts = []
        with patch.object(orchestrator, "_repo", return_value=TotalRepo()), patch.object(
            orchestrator, "Specialist", FakeSpecialist
        ):
            result = await orchestrator.implement_phase(
                {}, "Phase 1", "plan-test", TARGET_REPO, branch="kit/plan-test"
            )

        self.assertEqual(result["status"], "ok")
        prompt = FakeSpecialist.prompts[0]
        self.assertIn("public/file6.js (over 120000 total characters)", prompt)
        self.assertNotIn('"public/file6.js":', prompt)

    async def test_unsafe_reused_card_scope_stops_before_branch_or_model(self):
        class UnsafeRepo(FakeRepo):
            def __init__(self):
                super().__init__()
                self.branch_calls = []

            def read(self, path, ref="main"):
                if path.startswith("plan/"):
                    return "## Goal\nUnsafe\n## Scope\n../outside.py\n"
                return super().read(path, ref=ref)

            def ensure_branch(self, branch, base="main"):
                self.branch_calls.append(branch)

        repo = UnsafeRepo()
        FakeSpecialist.prompts = []
        with patch.object(orchestrator, "_repo", return_value=repo), patch.object(
            orchestrator, "Specialist", FakeSpecialist
        ):
            result = await orchestrator.implement_phase(
                {}, "Phase 1", "plan-test", TARGET_REPO, branch="kit/plan-test"
            )

        self.assertEqual(result["status"], "error")
        self.assertIn("unsafe card Scope", result["error"])
        self.assertEqual(repo.branch_calls, [])
        self.assertEqual(FakeSpecialist.prompts, [])

    async def test_prompt_budget_returns_context_error_before_model_call(self):
        FakeSpecialist.prompts = []
        with patch.object(orchestrator, "_repo", return_value=FakeRepo()), patch.object(
            orchestrator, "Specialist", FakeSpecialist
        ):
            result = await orchestrator.implement_phase(
                {},
                "x" * 160001,
                "plan-test",
                TARGET_REPO,
                branch="kit/plan-test",
            )

        self.assertEqual(result["status"], "error")
        self.assertIn("CONTEXT-ERROR", result["error"])
        self.assertIn("160000", result["error"])
        self.assertEqual(FakeSpecialist.prompts, [])


if __name__ == "__main__":
    unittest.main()
