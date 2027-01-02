import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

import workflows.orchestrator as orchestrator

TARGET_REPO = "NicoGenti/mistral-kit-test"


def pr_change(path, original, content, status="modified"):
    return {
        "path": path,
        "previous_path": path,
        "status": status,
        "original": original,
        "content": content,
        "patch": "@@ test diff @@\n",
    }


class ReviewActivityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.card = (
            "## Goal\nAdd conversion\n"
            "## Success Criteria\nCorrect conversion\n"
            "## Scope\n"
            "utils/temperature.py\n"
            "tests/test_temperature.py\n"
            "## Test Plan\nRun unittest\n"
        )

    def make_repo(self, files):
        card = self.card

        class FakeRepo:
            def __init__(self):
                self.diff_branches = []

            def read(self, path, ref="main"):
                if path == "plan/in-progress/plan-test.md" and ref == "main":
                    return card
                return None

            def pull_request_diff(self, branch, base="main"):
                self.diff_branches.append((branch, base))
                return {"number": 7, "head_sha": "branch-head", "files": files}

        return FakeRepo()

    async def test_review_reads_actual_pr_diff_from_branch(self):
        content = "def celsius_to_fahrenheit(c):\n    return c * 9 / 5 + 32\n"
        repo = self.make_repo([
            pr_change("utils/temperature.py", "def old():\n    pass\n", content)
        ])
        prompts = []

        class FakeSpecialist:
            def __init__(self, agent_id, tier, repo):
                pass

            def ask(self, prompt, json_mode=False):
                prompts.append(prompt)
                return "VERDICT: APPROVED"

        with patch.object(orchestrator, "_repo", return_value=repo), patch.object(
            orchestrator, "Specialist", FakeSpecialist
        ):
            result = await orchestrator.review(
                {}, "plan-test", False, [], TARGET_REPO, branch="kit/plan-test"
            )

        self.assertTrue(result["approved"])
        self.assertEqual(result["head_sha"], "branch-head")
        self.assertEqual(repo.diff_branches, [("kit/plan-test", "main")])
        self.assertEqual(len(prompts), 1)
        self.assertIn("Original", prompts[0])
        self.assertIn("Changed", prompts[0])
        self.assertIn("Diff", prompts[0])
        self.assertIn("return c * 9 / 5 + 32", prompts[0])

    async def test_review_rejects_missing_changed_file(self):
        self.card = self.card.replace("utils/temperature.py", "utils/missing.py")
        repo = self.make_repo([
            pr_change("utils/missing.py", "old\n", None)
        ])

        with patch.object(orchestrator, "_repo", return_value=repo), patch.object(
            orchestrator, "Specialist"
        ) as specialist:
            result = await orchestrator.review(
                {}, "plan-test", False, [], TARGET_REPO, branch="kit/plan-test"
            )

        self.assertFalse(result["approved"])
        specialist.assert_not_called()

    async def test_review_rejects_invalid_python_before_model_review(self):
        repo = self.make_repo([
            pr_change("tests/test_temperature.py", "import unittest\n", "import unittest\n```\n")
        ])

        with patch.object(orchestrator, "_repo", return_value=repo), patch.object(
            orchestrator, "Specialist"
        ) as specialist:
            result = await orchestrator.review(
                {}, "plan-test", False, [], TARGET_REPO, branch="kit/plan-test"
            )

        self.assertFalse(result["approved"])
        self.assertIn("tests/test_temperature.py", result["review"])
        self.assertIn("syntax", result["review"].lower())
        specialist.assert_not_called()

    async def test_review_rejects_out_of_scope_pr_file(self):
        repo = self.make_repo([pr_change("package.json", "{}\n", '{"bad": true}\n')])

        with patch.object(orchestrator, "_repo", return_value=repo), patch.object(
            orchestrator, "Specialist"
        ) as specialist:
            result = await orchestrator.review(
                {}, "plan-test", False, [], TARGET_REPO, branch="kit/plan-test"
            )

        self.assertFalse(result["approved"])
        self.assertIn("package.json", result["review"])
        self.assertIn("Scope", result["review"])
        specialist.assert_not_called()

    async def test_review_rejects_unjustified_integral_rewrite(self):
        original = "".join(f"line {index}\n" for index in range(20))
        rewritten = "".join(f"rewritten {index}\n" for index in range(20))
        repo = self.make_repo([
            pr_change("utils/temperature.py", original, rewritten)
        ])

        with patch.object(orchestrator, "_repo", return_value=repo), patch.object(
            orchestrator, "Specialist"
        ) as specialist:
            result = await orchestrator.review(
                {}, "plan-test", False, [], TARGET_REPO, branch="kit/plan-test"
            )

        self.assertFalse(result["approved"])
        self.assertIn("rewrite", result["review"].lower())
        specialist.assert_not_called()

    def test_verdict_parser_fails_closed(self):
        self.assertFalse(orchestrator._verdict_approved(None))
        self.assertFalse(orchestrator._verdict_approved("looks good to me"))
        self.assertFalse(orchestrator._verdict_approved(
            "VERDICT: REJECTED - blocking\nVERDICT: APPROVED"
        ))
        self.assertTrue(orchestrator._verdict_approved("VERDICT: APPROVED"))
        self.assertTrue(orchestrator._verdict_approved("verdict: approved\n- note"))

    async def test_review_rejects_an_ambiguous_verdict(self):
        repo = self.make_repo([
            pr_change("utils/temperature.py", "old\n", "new\n")
        ])

        class FakeSpecialist:
            def __init__(self, agent_id, tier, repo):
                pass

            def ask(self, prompt, json_mode=False):
                return "VERDICT: REJECTED - blocking\nVERDICT: APPROVED"

        with patch.object(orchestrator, "_repo", return_value=repo), patch.object(
            orchestrator, "Specialist", FakeSpecialist
        ):
            result = await orchestrator.review(
                {}, "plan-test", False, [], TARGET_REPO, branch="kit/plan-test"
            )

        self.assertFalse(result["approved"])

    async def test_auto_approve_rejects_without_green_ci(self):
        repo = self.make_repo([
            pr_change("utils/temperature.py", "old\n", "new\n")
        ])

        with patch.object(orchestrator, "_repo", return_value=repo), patch.object(
            orchestrator, "Specialist"
        ) as specialist:
            result = await orchestrator.auto_approve(
                {}, "plan-test", [], ["VERDICT: REJECTED"], TARGET_REPO,
                branch="kit/plan-test",
                ci={"state": "failure", "sha": "branch-head", "failed": ["ci"]},
            )

        self.assertFalse(result["approved"])
        self.assertIn("CI", result["review"])
        specialist.assert_not_called()

    async def test_auto_approve_rejects_out_of_scope_with_green_ci(self):
        repo = self.make_repo([pr_change("package.json", "{}\n", '{"bad": true}\n')])

        with patch.object(orchestrator, "_repo", return_value=repo), patch.object(
            orchestrator, "Specialist"
        ) as specialist:
            result = await orchestrator.auto_approve(
                {}, "plan-test", [], ["VERDICT: REJECTED"], TARGET_REPO,
                branch="kit/plan-test",
                ci={"state": "success", "sha": "branch-head", "failed": []},
            )

        self.assertFalse(result["approved"])
        self.assertIn("Scope", result["review"])
        specialist.assert_not_called()

    async def test_auto_approve_rejects_unjustified_rewrite_with_green_ci(self):
        original = "".join(f"line {index}\n" for index in range(20))
        rewritten = "".join(f"rewritten {index}\n" for index in range(20))
        repo = self.make_repo([
            pr_change("utils/temperature.py", original, rewritten)
        ])

        with patch.object(orchestrator, "_repo", return_value=repo), patch.object(
            orchestrator, "Specialist"
        ) as specialist:
            result = await orchestrator.auto_approve(
                {}, "plan-test", [], ["VERDICT: REJECTED"], TARGET_REPO,
                branch="kit/plan-test",
                ci={"state": "success", "sha": "branch-head", "failed": []},
            )

        self.assertFalse(result["approved"])
        self.assertIn("rewrite", result["review"].lower())
        specialist.assert_not_called()

    async def test_auto_approve_allows_in_scope_diff_with_green_ci(self):
        repo = self.make_repo([
            pr_change("utils/temperature.py", "old\n", "new\n")
        ])
        prompts = []

        class FakeSpecialist:
            def __init__(self, agent_id, tier, repo):
                pass

            def ask(self, prompt, json_mode=False):
                prompts.append(prompt)
                return "VERDICT: APPROVED"

        with patch.object(orchestrator, "_repo", return_value=repo), patch.object(
            orchestrator, "Specialist", FakeSpecialist
        ):
            result = await orchestrator.auto_approve(
                {}, "plan-test", [], ["VERDICT: REJECTED"], TARGET_REPO,
                branch="kit/plan-test",
                ci={"state": "success", "sha": "branch-head", "failed": []},
            )

        self.assertTrue(result["approved"])
        self.assertEqual(result["head_sha"], "branch-head")
        self.assertIn("Original", prompts[0])
        self.assertIn("Changed", prompts[0])
        self.assertIn("success", prompts[0])


class WorkflowReviewTests(unittest.IsolatedAsyncioTestCase):
    async def _run_flow(
        self,
        rounds=None,
        max_review_rounds=1,
        request=None,
        target_repo=TARGET_REPO,
        auto_approved=False,
        apply_failures=0,
        merge_result=None,
        ci_sha="branch-head",
        rejection_text=None,
    ):
        """Drive the workflow; rounds is a list of (review_approved, ci_state)."""
        rounds = rounds or [(True, "success")]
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
        implement_phase = AsyncMock(return_value={
            "implementation": (
                "```utils/temperature.py\n"
                "def celsius_to_fahrenheit(c):\n"
                "    return c * 9 / 5 + 32\n"
                "```\n"
            ),
            "branch": "kit/plan-test",
        })
        test_phase = AsyncMock(return_value={
            "tests": "```tests/test_temperature.py\nimport unittest\n```",
            "branch": "kit/plan-test",
        })
        apply_state = {"count": 0}

        async def apply_side_effect(
            spec, outputs, message, repo, branch=None, targeted=False
        ):
            apply_state["count"] += 1
            if apply_state["count"] <= apply_failures:
                return {
                    "status": "error",
                    "error": "path outside Scope: src/other.py",
                }
            return {
                "status": "ok",
                "written": [block["path"] for block in outputs],
            }

        apply_files = AsyncMock(side_effect=apply_side_effect)
        open_pull_request = AsyncMock(return_value={
            "status": "ok",
            "number": 7,
            "head_sha": "branch-head",
            "url": "https://example.test/pr/7",
        })

        def sequenced(values, factory):
            state = {"index": 0}

            def next_value(*args, **kwargs):
                index = min(state["index"], len(values) - 1)
                state["index"] += 1
                return factory(values[index])

            return next_value

        review = AsyncMock(side_effect=sequenced(
            rounds,
            lambda item: {
                "approved": item[0],
                "review": (
                    "VERDICT: APPROVED"
                    if item[0]
                    else rejection_text or "VERDICT: REJECTED"
                ),
                "security_review": None,
                "head_sha": "branch-head",
                "pr_number": 7,
            },
        ))
        ci_status = AsyncMock(side_effect=sequenced(
            rounds,
            lambda item: {
                "state": item[1],
                "sha": ci_sha,
                "failed": [] if item[1] == "success" else ["ci"],
            },
        ))
        auto_approve = AsyncMock(return_value={
            "approved": auto_approved,
            "review": (
                "VERDICT: APPROVED" if auto_approved else "VERDICT: REJECTED"
            ),
            "head_sha": "branch-head",
            "pr_number": 7,
        })
        merge_pull_request = AsyncMock(return_value=merge_result or {
            "status": "ok",
            "merged": True,
            "sha": "merge-sha",
            "message": "merged",
            "number": 7,
        })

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
            board_release=board_release,
            coach=coach,
            implement_phase=implement_phase,
            test_phase=test_phase,
            apply_files=apply_files,
            open_pull_request=open_pull_request,
            review=review,
            ci_status=ci_status,
            auto_approve=auto_approve,
            merge_pull_request=merge_pull_request,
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
            "implement_phase": implement_phase,
            "test_phase": test_phase,
            "apply_files": apply_files,
            "open_pull_request": open_pull_request,
            "review": review,
            "ci_status": ci_status,
            "auto_approve": auto_approve,
            "merge_pull_request": merge_pull_request,
            "wait_for_input": workflow.wait_for_input,
            "bootstrap": bootstrap,
            "intake": intake,
        }

    def assert_card_completed(self, result):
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
        self.assertIn("completata", result["output"].content[0].text)

    def assert_card_still_in_progress(self, result):
        result["merge_pull_request"].assert_not_awaited()
        self.assertEqual(
            result["board_move"].await_args_list,
            [call("plan-test", "draft", "in-progress", TARGET_REPO)],
        )
        result["coach"].assert_not_awaited()
        result["board_release"].assert_not_awaited()
        text = result["output"].content[0].text
        self.assertIn("non completata", text)
        self.assertIn("plan/in-progress/plan-test.md", text)

    async def test_approval_merges_pr_and_completes_card(self):
        result = await self._run_flow(rounds=[(True, "success")])

        self.assert_card_completed(result)
        result["auto_approve"].assert_not_awaited()
        result["open_pull_request"].assert_awaited_once_with(
            "plan-test", "kit/plan-test", TARGET_REPO
        )
        merge = result["merge_pull_request"]
        merge.assert_awaited_once()
        self.assertEqual(
            merge.await_args.args[:3],
            ("plan-test", "kit/plan-test", TARGET_REPO),
        )
        self.assertTrue(merge.await_args.kwargs["approved"])
        self.assertEqual(merge.await_args.kwargs["reviewed_sha"], "branch-head")
        self.assertEqual(merge.await_args.kwargs["ci"]["state"], "success")

    async def test_every_activity_works_on_the_kit_branch(self):
        result = await self._run_flow()

        for mock in (result["implement_phase"], result["test_phase"]):
            for single in mock.await_args_list:
                self.assertEqual(single.kwargs["branch"], "kit/plan-test")
                self.assertEqual(single.args[3], TARGET_REPO)
        for single in result["apply_files"].await_args_list:
            self.assertEqual(single.kwargs["branch"], "kit/plan-test")
            self.assertEqual(single.args[3], TARGET_REPO)
        self.assertEqual(
            [
                single.kwargs.get("targeted", False)
                for single in result["apply_files"].await_args_list
            ],
            [True, False],
        )
        result["ci_status"].assert_awaited_once_with(
            TARGET_REPO, branch="kit/plan-test"
        )
        self.assertEqual(
            result["review"].await_args.kwargs["branch"], "kit/plan-test"
        )
        self.assertEqual(
            result["review"].await_args.args[3],
            ["utils/temperature.py", "tests/test_temperature.py"],
        )

    async def test_rejected_review_leaves_main_untouched(self):
        result = await self._run_flow(rounds=[(False, "success")])

        self.assert_card_still_in_progress(result)
        result["auto_approve"].assert_awaited_once()
        self.assertEqual(
            result["auto_approve"].await_args.kwargs["ci"]["state"], "success"
        )
        self.assertEqual(
            result["auto_approve"].await_args.kwargs["branch"], "kit/plan-test"
        )
        self.assertEqual(
            result["auto_approve"].await_args.args[3], ["VERDICT: REJECTED"]
        )
        self.assertIn("nessun merge", result["output"].content[0].text)

    async def test_red_ci_blocks_merge_even_with_approved_review(self):
        result = await self._run_flow(rounds=[(True, "failure")])

        self.assert_card_still_in_progress(result)
        result["auto_approve"].assert_not_awaited()
        self.assertIn("nessun merge", result["output"].content[0].text)

    async def test_ci_head_mismatch_blocks_merge(self):
        # Review and auto-approve report "branch-head", CI reports another head.
        result = await self._run_flow(
            rounds=[(True, "success")],
            ci_sha="other-head",
            auto_approved=True,
        )

        self.assert_card_still_in_progress(result)

    async def test_retry_on_branch_then_merge(self):
        result = await self._run_flow(
            rounds=[(False, "failure"), (True, "success")],
            max_review_rounds=2,
        )

        self.assert_card_completed(result)
        self.assertEqual(result["implement_phase"].await_count, 2)
        self.assertEqual(result["review"].await_count, 2)
        self.assertEqual(result["ci_status"].await_count, 2)
        self.assertEqual(result["open_pull_request"].await_count, 2)
        result["merge_pull_request"].assert_awaited_once()
        second_phase = result["implement_phase"].await_args_list[1].args[1]
        self.assertIn("round 2", second_phase)
        self.assertIn("CI on kit/plan-test", second_phase)
        self.assertIn("VERDICT: REJECTED", second_phase)

    async def test_full_review_feedback_reaches_the_next_round(self):
        rejection = "VERDICT: REJECTED\n" + ("detail " * 400)
        result = await self._run_flow(
            rounds=[(False, "failure"), (True, "success")],
            max_review_rounds=2,
            rejection_text=rejection,
        )

        second_phase = result["implement_phase"].await_args_list[1].args[1]
        self.assertIn(rejection, second_phase)
        self.assertGreater(len(rejection), 1500)

    async def test_auto_approve_with_green_ci_merges(self):
        result = await self._run_flow(
            rounds=[(False, "success")], auto_approved=True
        )

        self.assert_card_completed(result)
        result["auto_approve"].assert_awaited_once()
        result["merge_pull_request"].assert_awaited_once()
        self.assertEqual(
            result["merge_pull_request"].await_args.kwargs["reviewed_sha"],
            "branch-head",
        )

    async def test_apply_error_feeds_retry_on_the_branch(self):
        result = await self._run_flow(
            rounds=[(True, "success")],
            max_review_rounds=2,
            apply_failures=1,
        )

        self.assert_card_completed(result)
        self.assertEqual(result["implement_phase"].await_count, 2)
        self.assertEqual(result["review"].await_count, 1)
        result["merge_pull_request"].assert_awaited_once()
        second_phase = result["implement_phase"].await_args_list[1].args[1]
        self.assertIn("path outside Scope", second_phase)

    async def test_merge_refusal_leaves_card_in_progress(self):
        result = await self._run_flow(
            merge_result={"status": "error", "error": "PR head mismatch"}
        )

        result["merge_pull_request"].assert_awaited_once()
        self.assertEqual(
            result["board_move"].await_args_list,
            [call("plan-test", "draft", "in-progress", TARGET_REPO)],
        )
        result["coach"].assert_not_awaited()
        result["board_release"].assert_not_awaited()
        text = result["output"].content[0].text
        self.assertIn("non completata", text)
        self.assertIn("Main intatto", text)

    async def test_startup_request_skips_initial_input_prompt(self):
        result = await self._run_flow(request="Add startup feature")

        result["wait_for_input"].assert_not_awaited()
        self.assertEqual(result["intake"].await_args.args[0], "Add startup feature")

    async def test_target_repo_is_propagated_to_activities(self):
        target_repo = "NicoGenti/other-repo"
        result = await self._run_flow(target_repo=target_repo)

        result["bootstrap"].assert_awaited_once_with(target_repo)
        self.assertEqual(result["review"].await_args.args[4], target_repo)
        self.assertEqual(result["board_move"].await_args.args[3], target_repo)
        self.assertEqual(result["ci_status"].await_args.args[0], target_repo)
        self.assertEqual(
            result["open_pull_request"].await_args.args[2], target_repo
        )
        for apply_call in result["apply_files"].await_args_list:
            self.assertEqual(apply_call.args[3], target_repo)


if __name__ == "__main__":
    unittest.main()
