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
        self.assertNotIn("icon-512.png", prompt)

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


if __name__ == "__main__":
    unittest.main()
