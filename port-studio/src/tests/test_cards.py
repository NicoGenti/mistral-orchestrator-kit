import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import workflows.orchestrator as orchestrator
from workflows import plan_board

TARGET_REPO = "NicoGenti/mistral-kit-test"


class BoardRepo:
    def __init__(self, body):
        self.body = body
        self.updates = []

    def get_contents(self, path):
        return SimpleNamespace(sha="blob-sha", decoded_content=self.body.encode())

    def update_file(self, path, message, content, sha, branch):
        self.updates.append((path, message, content, sha, branch))
        self.body = content


class ClaimTransferTests(unittest.TestCase):
    def setUp(self):
        self.body = "---\nmemory: old-session\n---\n\n## Goal\nExisting\n"

    def test_transfer_requires_and_accepts_the_exact_previous_claim(self):
        repo = BoardRepo(self.body)
        with patch.object(plan_board, "_repo", return_value=repo):
            result = plan_board.claim(
                "token", TARGET_REPO, "in-progress", "plan-test",
                "new-session", expected_memory="old-session",
            )

        self.assertEqual(result.status, "ok")
        self.assertIn("memory: new-session", repo.body)
        self.assertEqual(len(repo.updates), 1)

    def test_stale_expected_claim_returns_claim_conflict_without_write(self):
        repo = BoardRepo(self.body)
        with patch.object(plan_board, "_repo", return_value=repo):
            result = plan_board.claim(
                "token", TARGET_REPO, "in-progress", "plan-test",
                "new-session", expected_memory="stale-session",
            )

        self.assertEqual(result.status, "error")
        self.assertEqual(result.error, "claim_conflict")
        self.assertEqual(result.to_dict()["code"], "claim_conflict")
        self.assertEqual(repo.updates, [])

    def test_conflicting_claim_returns_claim_conflict_without_write(self):
        repo = BoardRepo(self.body)
        with patch.object(plan_board, "_repo", return_value=repo):
            result = plan_board.claim(
                "token", TARGET_REPO, "in-progress", "plan-test", "new-session"
            )

        self.assertEqual(result.status, "error")
        self.assertEqual(result.error, "claim_conflict")
        self.assertEqual(repo.updates, [])


class InventoryTests(unittest.TestCase):
    def test_inventory_exposes_goal_scope_and_claim(self):
        cards = {
            "plan/draft/plan-draft.md": (
                "---\n---\n## Goal\nDraft goal\n## Scope\nsrc/draft.py\n"
            ),
            "plan/in-progress/plan-active.md": (
                "---\nmemory: session-old\n---\n"
                "## Goal\nActive goal\n## Scope\nsrc/active.py\n"
            ),
        }

        class FakeRepo:
            def read_dir(self, path):
                prefix = path + "/"
                return [name for name in cards if name.startswith(prefix)]

            def read(self, path, ref="main"):
                return cards.get(path)

        inventory = orchestrator._card_inventory(FakeRepo())

        self.assertEqual(len(inventory), 2)
        active = next(card for card in inventory if card["slug"] == "plan-active")
        self.assertEqual(active["goal"], "Active goal")
        self.assertEqual(active["scope"], "src/active.py")
        self.assertEqual(active["memory"], "session-old")


class IntakeTests(unittest.IsolatedAsyncioTestCase):
    async def test_intake_separates_intent_and_exposes_card_claims(self):
        prompts = []

        class FakeRouter:
            def __init__(self, agent_id, tier):
                pass

            def ask(self, prompt, json_mode=False):
                prompts.append(prompt)
                return {
                    "is_ambiguous": False,
                    "restatement": "",
                    "triage": "DEEP",
                    "security_sensitive": False,
                    "intent": "implementation",
                    "reuse_slug": "plan-existing",
                }

        memory = {
            "profile": "profile",
            "legacy_progress": "",
            "legacy_decisions": "",
            "cards": [{
                "slug": "plan-existing",
                "goal": "Existing goal",
                "scope": "src/app.py",
                "memory": "old-session",
            }],
        }
        with patch.object(orchestrator, "Specialist", FakeRouter):
            result = await orchestrator.intake("Implement the existing goal", memory)

        self.assertEqual(result["reuse_slug"], "plan-existing")
        self.assertEqual(result["request"], "Implement the existing goal")
        prompt = prompts[0]
        self.assertIn("read_only", prompt)
        self.assertIn("implementation", prompt)
        self.assertIn("reuse_slug", prompt)
        self.assertIn("Existing goal", prompt)
        self.assertIn("src/app.py", prompt)
        self.assertIn("old-session", prompt)


class BootstrapReadOnlyTests(unittest.IsolatedAsyncioTestCase):
    async def test_bootstrap_never_creates_scaffold_or_memory(self):
        class FakeRepo:
            def __init__(self):
                self.writes = []

            def read(self, path, ref="main"):
                return None

            def read_dir(self, path):
                return []

            def write(self, path, content, message, branch="main"):
                self.writes.append(path)

        repo = FakeRepo()
        with patch.object(orchestrator, "_repo", return_value=repo), patch.object(
            orchestrator, "Specialist"
        ) as specialist:
            result = await orchestrator.bootstrap(None)

        self.assertFalse(result["scaffold_ok"])
        self.assertFalse(result["profiler_ran"])
        self.assertEqual(repo.writes, [])
        specialist.assert_not_called()

    async def test_scaffold_creation_preserves_existing_profile_and_readme(self):
        class FakeRepo:
            def __init__(self):
                self.writes = []

            def read(self, path, ref="main"):
                if path == ".mistral-kit/PROJECT-PROFILE.md":
                    return "existing profile"
                if path == "plan/README.md":
                    return "existing board instructions"
                return None

            def read_dir(self, path):
                return []

            def write(self, path, content, message, branch="main"):
                self.writes.append(path)

        repo = FakeRepo()
        with patch.object(orchestrator, "_repo", return_value=repo), patch.object(
            orchestrator, "Specialist"
        ) as specialist:
            result = await orchestrator.ensure_scaffold(TARGET_REPO)

        self.assertTrue(result["scaffold_ok"])
        self.assertFalse(result["profiler_ran"])
        specialist.assert_not_called()
        self.assertNotIn(".mistral-kit/PROJECT-PROFILE.md", repo.writes)
        self.assertNotIn("plan/README.md", repo.writes)
        self.assertEqual(len(repo.writes), 4)


class WorkflowCardTests(unittest.IsolatedAsyncioTestCase):
    async def run_flow(
        self,
        decision,
        cards=None,
        scaffold_ok=True,
        wait_choice="confirm",
        explore_result=None,
        claim_result=None,
    ):
        memory = {
            "session_id": "session-test",
            "target_repo": TARGET_REPO,
            "max_review_rounds": 1,
            "profile": "profile",
            "repo_map": "map",
            "legacy_progress": "",
            "legacy_decisions": "",
            "scaffold_ok": scaffold_ok,
            "cards": cards or [],
            "profiler_ran": False,
        }
        mocks = {
            "bootstrap": AsyncMock(return_value=memory),
            "intake": AsyncMock(return_value=decision),
            "explore": AsyncMock(
                return_value=explore_result
                or {"status": "ok", "findings": "src/app.py: finding"}
            ),
            "plan": AsyncMock(return_value={
                "status": "ok", "slug": "plan-new", "plan_body": "body"
            }),
            "board_new": AsyncMock(return_value={"status": "ok"}),
            "board_claim": AsyncMock(
                return_value=claim_result or {"status": "ok"}
            ),
            "board_move": AsyncMock(return_value={"status": "ok"}),
            "write_memory": AsyncMock(),
            "ensure_scaffold": AsyncMock(return_value={
                "profile": "profile", "scaffold_ok": True, "profiler_ran": False
            }),
            "implement_phase": AsyncMock(return_value={
                "status": "error", "error": "stop after routing"
            }),
        }

        class FakeWorkflow:
            def __init__(self):
                self.wait_for_input = AsyncMock(return_value=SimpleNamespace(
                    choice=wait_choice,
                    message=[SimpleNamespace(text="Do thing")],
                ))

        workflow = FakeWorkflow()
        with patch.multiple(orchestrator, **mocks), patch.object(
            orchestrator.workflows_mistralai,
            "send_assistant_message",
            AsyncMock(),
        ):
            output = await orchestrator.OrchestratorWorkflow.run.__wrapped__(
                workflow,
                orchestrator.KitInput(request="Do thing", target_repo=TARGET_REPO),
            )
        return output, mocks, workflow

    @staticmethod
    def decision(**overrides):
        value = {
            "is_ambiguous": False,
            "restatement": "",
            "triage": "DEEP",
            "security_sensitive": False,
            "intent": "implementation",
            "reuse_slug": "",
        }
        value.update(overrides)
        return value

    @staticmethod
    def card(memory="", column="in-progress"):
        return {
            "slug": "plan-existing",
            "column": column,
            "path": f"plan/{column}/plan-existing.md",
            "goal": "Existing goal",
            "scope": "src/app.py",
            "memory": memory,
        }

    async def test_read_only_intent_has_no_writes_even_if_scaffold_is_missing(self):
        output, mocks, _ = await self.run_flow(
            self.decision(intent="read_only"), scaffold_ok=False
        )

        self.assertIn("src/app.py", output.content[0].text)
        for name in (
            "write_memory", "ensure_scaffold", "plan", "board_new",
            "board_claim", "implement_phase",
        ):
            mocks[name].assert_not_awaited()

    async def test_missing_intent_fails_toward_implementation(self):
        decision = self.decision()
        del decision["intent"]

        output, mocks, _ = await self.run_flow(decision)

        mocks["implement_phase"].assert_awaited_once()
        self.assertIn("Implement error", output.content[0].text)

    async def test_unclaimed_card_is_reused_without_new_card_or_plan(self):
        output, mocks, workflow = await self.run_flow(
            self.decision(reuse_slug="plan-existing"), cards=[self.card()]
        )

        mocks["board_new"].assert_not_awaited()
        mocks["plan"].assert_not_awaited()
        mocks["board_claim"].assert_awaited_once_with(
            "plan-existing", "in-progress", "session-test", "", TARGET_REPO
        )
        mocks["implement_phase"].assert_awaited_once()
        workflow.wait_for_input.assert_not_awaited()

    async def test_draft_card_is_reused_then_moved(self):
        _, mocks, _ = await self.run_flow(
            self.decision(reuse_slug="plan-existing"),
            cards=[self.card(column="draft")],
        )

        mocks["board_new"].assert_not_awaited()
        mocks["board_move"].assert_awaited_once_with(
            "plan-existing", "draft", "in-progress", TARGET_REPO
        )

    async def test_declined_transfer_has_no_writes_duplicates_or_implementation(self):
        output, mocks, _ = await self.run_flow(
            self.decision(reuse_slug="plan-existing"),
            cards=[self.card(memory="old-session")],
            wait_choice="decline",
        )

        self.assertIn("rifiutato", output.content[0].text)
        for name in (
            "board_claim", "write_memory", "explore", "plan",
            "board_new", "implement_phase",
        ):
            mocks[name].assert_not_awaited()

    async def test_confirmed_transfer_uses_exact_claim_and_stops_on_conflict(self):
        output, mocks, _ = await self.run_flow(
            self.decision(reuse_slug="plan-existing"),
            cards=[self.card(memory="old-session")],
            wait_choice="confirm",
            claim_result={"status": "error", "error": "claim_conflict"},
        )

        mocks["board_claim"].assert_awaited_once_with(
            "plan-existing", "in-progress", "session-test", "old-session", TARGET_REPO
        )
        mocks["explore"].assert_not_awaited()
        mocks["implement_phase"].assert_not_awaited()
        mocks["board_new"].assert_not_awaited()
        self.assertIn("claim_conflict", output.content[0].text)

    async def test_explorer_error_stops_before_plan_and_implementation(self):
        output, mocks, _ = await self.run_flow(
            self.decision(),
            explore_result={"status": "error", "error": "bad grounding"},
        )

        self.assertIn("bad grounding", output.content[0].text)
        mocks["plan"].assert_not_awaited()
        mocks["board_new"].assert_not_awaited()
        mocks["implement_phase"].assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
