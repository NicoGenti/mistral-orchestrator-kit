import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

import workflows.orchestrator as orchestrator


class ReviewActivityTests(unittest.IsolatedAsyncioTestCase):
    async def test_review_reads_actual_changed_files(self):
        files = {
            "plan/in-progress/plan-test.md": (
                "## Goal\nAdd conversion\n"
                "## Success Criteria\nCorrect conversion\n"
                "## Scope\nutils/temperature.py\n"
                "## Test Plan\nRun unittest\n"
            ),
            "utils/temperature.py": (
                "def celsius_to_fahrenheit(c):\n    return c * 9 / 5 + 32\n"
            ),
        }
        prompts = []

        class FakeRepo:
            def read(self, path):
                return files.get(path)

        class FakeSpecialist:
            def __init__(self, agent_id, tier, repo):
                pass

            def ask(self, prompt, json_mode=False):
                prompts.append(prompt)
                return "VERDICT: APPROVED"

        with patch.object(orchestrator, "_repo", return_value=FakeRepo()), patch.object(
            orchestrator, "Specialist", FakeSpecialist
        ):
            result = await orchestrator.review(
                {}, "plan-test", False, ["utils/temperature.py"]
            )

        self.assertTrue(result["approved"])
        self.assertEqual(len(prompts), 1)
        self.assertIn("Changed files", prompts[0])
        self.assertIn("def celsius_to_fahrenheit(c):", prompts[0])
        self.assertIn("return c * 9 / 5 + 32", prompts[0])

    async def test_review_rejects_missing_changed_file(self):
        card = (
            "## Goal\nAdd conversion\n"
            "## Success Criteria\nCorrect conversion\n"
            "## Scope\nutils/temperature.py\n"
            "## Test Plan\nRun unittest\n"
        )

        class FakeRepo:
            def read(self, path):
                return card if path.startswith("plan/") else None

        with patch.object(orchestrator, "_repo", return_value=FakeRepo()), patch.object(
            orchestrator, "Specialist"
        ) as specialist:
            result = await orchestrator.review(
                {}, "plan-test", False, ["utils/missing.py"]
            )

        self.assertFalse(result["approved"])
        self.assertIn("utils/missing.py", result["review"])
        specialist.assert_not_called()

    async def test_review_rejects_invalid_python_before_model_review(self):
        card = (
            "## Goal\nAdd conversion\n"
            "## Success Criteria\nCorrect conversion\n"
            "## Scope\ntests/test_temperature.py\n"
            "## Test Plan\nRun unittest\n"
        )
        files = {
            "plan/in-progress/plan-test.md": card,
            "tests/test_temperature.py": "import unittest\n```\n",
        }

        class FakeRepo:
            def read(self, path):
                return files.get(path)

        with patch.object(orchestrator, "_repo", return_value=FakeRepo()), patch.object(
            orchestrator, "Specialist"
        ) as specialist:
            result = await orchestrator.review(
                {}, "plan-test", False, ["tests/test_temperature.py"]
            )

        self.assertFalse(result["approved"])
        self.assertIn("tests/test_temperature.py", result["review"])
        self.assertIn("syntax", result["review"].lower())
        specialist.assert_not_called()


class WorkflowReviewTests(unittest.IsolatedAsyncioTestCase):
    async def _run_flow(self, approved, max_review_rounds=1):
        memory = {
            "session_id": "session-test",
            "target_repo": "NicoGenti/mistral-kit-test",
            "max_review_rounds": max_review_rounds,
            "profile": "profile",
            "repo_map": "map",
            "legacy_progress": "",
            "legacy_decisions": "",
            "profiler_ran": False,
        }
        board_move = AsyncMock(return_value={"status": "ok"})
        board_release = AsyncMock(return_value={"status": "ok"})
        coach = AsyncMock(return_value={"coach": "NONE"})
        review = AsyncMock(return_value={
            "approved": approved,
            "review": "VERDICT: APPROVED" if approved else "VERDICT: REJECTED",
            "security_review": None,
        })
        apply_files = AsyncMock(side_effect=lambda spec, outputs, message: {
            "status": "ok",
            "written": [block["path"] for block in outputs],
        })

        class FakeWorkflow:
            async def wait_for_input(self, input):
                return SimpleNamespace(
                    message=[SimpleNamespace(text="Add temperature conversion")]
                )

        with patch.multiple(
            orchestrator,
            bootstrap=AsyncMock(return_value=memory),
            intake=AsyncMock(return_value={
                "is_ambiguous": False,
                "restatement": "",
                "triage": "DEEP",
                "security_sensitive": False,
            }),
            write_memory=AsyncMock(),
            explore=AsyncMock(return_value={"findings": "findings"}),
            plan=AsyncMock(return_value={"slug": "plan-test", "plan_body": "body"}),
            board_new=AsyncMock(return_value={"status": "ok"}),
            board_move=board_move,
            implement_phase=AsyncMock(return_value={
                "implementation": (
                    "```utils/temperature.py\n"
                    "def celsius_to_fahrenheit(c):\n"
                    "    return c * 9 / 5 + 32\n"
                    "```\n"
                    "```README.md\n"
                    "## Come testare\n"
                    "```"
                )
            }),
            apply_files=apply_files,
            test_phase=AsyncMock(return_value={
                "tests": "```tests/test_temperature.py\nimport unittest\n```"
            }),
            review=review,
            coach=coach,
            board_release=board_release,
        ), patch.object(
            orchestrator.workflows_mistralai,
            "send_assistant_message",
            AsyncMock(),
        ):
            output = await orchestrator.OrchestratorWorkflow.run.__wrapped__(
                FakeWorkflow(), orchestrator.KitInput()
            )

        return output, board_move, board_release, coach, review

    async def test_rejection_leaves_card_in_progress(self):
        output, board_move, board_release, coach, review = await self._run_flow(False)

        self.assertIn("non completata", output.content[0].text)
        self.assertIn("plan/in-progress/plan-test.md", output.content[0].text)
        self.assertEqual(
            board_move.await_args_list,
            [call("plan-test", "draft", "in-progress")],
        )
        coach.assert_not_awaited()
        board_release.assert_not_awaited()
        self.assertEqual(
            review.await_args.args[3],
            ["utils/temperature.py", "README.md", "tests/test_temperature.py"],
        )

    async def test_approval_completes_card_after_actual_review_round(self):
        output, board_move, board_release, coach, review = await self._run_flow(
            True, max_review_rounds=2
        )

        self.assertEqual(
            board_move.await_args_list,
            [
                call("plan-test", "draft", "in-progress"),
                call("plan-test", "in-progress", "qa"),
                call("plan-test", "qa", "complete"),
            ],
        )
        coach.assert_awaited_once()
        board_release.assert_awaited_once_with("plan-test", "complete")
        self.assertIn("completata (1 round di review)", output.content[0].text)
        self.assertEqual(
            review.await_args.args[3],
            ["utils/temperature.py", "README.md", "tests/test_temperature.py"],
        )


if __name__ == "__main__":
    unittest.main()
