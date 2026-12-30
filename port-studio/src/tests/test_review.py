import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

import workflows.orchestrator as orchestrator

TARGET_REPO = "NicoGenti/mistral-kit-test"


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
                {}, "plan-test", False, ["utils/temperature.py"], TARGET_REPO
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
                {}, "plan-test", False, ["utils/missing.py"], TARGET_REPO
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
                {}, "plan-test", False, ["tests/test_temperature.py"], TARGET_REPO
            )

        self.assertFalse(result["approved"])
        self.assertIn("tests/test_temperature.py", result["review"])
        self.assertIn("syntax", result["review"].lower())
        specialist.assert_not_called()


class WorkflowReviewTests(unittest.IsolatedAsyncioTestCase):
    async def _run_flow(
        self,
        approved,
        max_review_rounds=1,
        request=None,
        target_repo=TARGET_REPO,
        auto_approved=False,
    ):
        memory = {
            "session_id": "session-test",
            "target_repo": target_repo,
            "max_review_rounds": max_review_rounds,
            "profile": "profile",
            "repo_map": "map",
            "legacy_progress": "",
            "legacy_decisions": "",
            "profiler_ran": False,
        }
        bootstrap = AsyncMock(return_value=memory)
        intake = AsyncMock(return_value={
            "is_ambiguous": False,
            "restatement": "",
            "triage": "DEEP",
            "security_sensitive": False,
        })
        board_move = AsyncMock(return_value={"status": "ok"})
        board_release = AsyncMock(return_value={"status": "ok"})
        coach = AsyncMock(return_value={"coach": "NONE"})
        review = AsyncMock(return_value={
            "approved": approved,
            "review": "VERDICT: APPROVED" if approved else "VERDICT: REJECTED",
            "security_review": None,
        })
        auto_approve = AsyncMock(return_value={
            "approved": auto_approved,
            "review": "VERDICT: APPROVED" if auto_approved else "VERDICT: REJECTED",
        })
        apply_files = AsyncMock(
            side_effect=lambda spec, outputs, message, target_repo: {
                "status": "ok",
                "written": [block["path"] for block in outputs],
            }
        )

        class FakeWorkflow:
            def __init__(self):
                self.wait_for_input = AsyncMock(return_value=SimpleNamespace(
                    message=[SimpleNamespace(text="Add temperature conversion")]
                ))

        workflow = FakeWorkflow()
        with patch.multiple(
            orchestrator,
            bootstrap=bootstrap,
            intake=intake,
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
            auto_approve=auto_approve,
            coach=coach,
            board_release=board_release,
        ), patch.object(
            orchestrator.workflows_mistralai,
            "send_assistant_message",
            AsyncMock(),
        ):
            output = await orchestrator.OrchestratorWorkflow.run.__wrapped__(
                workflow,
                orchestrator.KitInput(request=request, target_repo=target_repo),
            )

        return {
            "output": output,
            "board_move": board_move,
            "board_release": board_release,
            "coach": coach,
            "review": review,
            "auto_approve": auto_approve,
            "wait_for_input": workflow.wait_for_input,
            "bootstrap": bootstrap,
            "intake": intake,
            "apply_files": apply_files,
        }

    async def test_rejection_leaves_card_in_progress(self):
        result = await self._run_flow(False)

        self.assertIn("non completata", result["output"].content[0].text)
        self.assertIn(
            "plan/in-progress/plan-test.md", result["output"].content[0].text
        )
        self.assertIn(
            "auto-approvazione", result["output"].content[0].text
        )
        self.assertEqual(
            result["board_move"].await_args_list,
            [call("plan-test", "draft", "in-progress", TARGET_REPO)],
        )
        result["coach"].assert_not_awaited()
        result["board_release"].assert_not_awaited()
        result["auto_approve"].assert_awaited_once()
        self.assertEqual(
            result["auto_approve"].await_args.args[3],
            ["VERDICT: REJECTED"],
        )
        self.assertEqual(
            result["review"].await_args.args[3],
            ["utils/temperature.py", "README.md", "tests/test_temperature.py"],
        )

    async def test_approval_completes_card_after_actual_review_round(self):
        result = await self._run_flow(True, max_review_rounds=2)

        self.assertEqual(
            result["board_move"].await_args_list,
            [
                call("plan-test", "draft", "in-progress", TARGET_REPO),
                call("plan-test", "in-progress", "qa", TARGET_REPO),
                call("plan-test", "qa", "complete", TARGET_REPO),
            ],
        )
        result["coach"].assert_awaited_once()
        result["board_release"].assert_awaited_once_with(
            "plan-test", "complete", TARGET_REPO
        )
        result["auto_approve"].assert_not_awaited()
        self.assertIn(
            "completata (1 round di review)", result["output"].content[0].text
        )
        self.assertEqual(
            result["review"].await_args.args[3],
            ["utils/temperature.py", "README.md", "tests/test_temperature.py"],
        )
        result["wait_for_input"].assert_awaited_once()

    async def test_auto_approve_completes_card_after_rejected_rounds(self):
        result = await self._run_flow(False, auto_approved=True)

        self.assertEqual(
            result["board_move"].await_args_list,
            [
                call("plan-test", "draft", "in-progress", TARGET_REPO),
                call("plan-test", "in-progress", "qa", TARGET_REPO),
                call("plan-test", "qa", "complete", TARGET_REPO),
            ],
        )
        result["coach"].assert_awaited_once()
        result["board_release"].assert_awaited_once_with(
            "plan-test", "complete", TARGET_REPO
        )
        self.assertIn(
            "completata (2 round di review)", result["output"].content[0].text
        )
        result["auto_approve"].assert_awaited_once()
        self.assertEqual(
            result["auto_approve"].await_args.args[2],
            ["utils/temperature.py", "README.md", "tests/test_temperature.py"],
        )
        self.assertEqual(
            result["auto_approve"].await_args.args[3],
            ["VERDICT: REJECTED"],
        )

    async def test_startup_request_skips_initial_input_prompt(self):
        result = await self._run_flow(True, request="Add startup feature")

        result["wait_for_input"].assert_not_awaited()
        self.assertEqual(result["intake"].await_args.args[0], "Add startup feature")

    async def test_target_repo_is_propagated_to_activities(self):
        target_repo = "NicoGenti/other-repo"
        result = await self._run_flow(True, target_repo=target_repo)

        result["bootstrap"].assert_awaited_once_with(target_repo)
        self.assertEqual(result["review"].await_args.args[4], target_repo)
        self.assertEqual(result["board_move"].await_args.args[3], target_repo)
        for apply_call in result["apply_files"].await_args_list:
            self.assertEqual(apply_call.args[3], target_repo)


if __name__ == "__main__":
    unittest.main()
