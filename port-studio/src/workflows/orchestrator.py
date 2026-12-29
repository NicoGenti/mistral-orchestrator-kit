"""mistral-orchestrator: the conversational workflow that runs the kit.

Implements port-studio/WORKFLOW.md: intake triage (NONE/LIGHT/DEEP) with
restatement confirmation, explore -> plan -> board -> implement -> test ->
review fan-out, coach, close. Session memory and the plan board live in the
target repository (.context/ and plan/).
"""

from __future__ import annotations

import json
import os
import uuid

import mistralai.workflows as workflows
import mistralai.workflows.plugins.mistralai as workflows_mistralai
from pydantic import BaseModel

from . import plan_board
from .repo_io import Repo
from .special import Specialist, render_task_spec, task_spec_is_complete

def _target_repo() -> str:
    return os.environ.get("KIT_TARGET_REPO", "NicoGenti/mistral-kit-test")


def _github_token() -> str:
    return (
        os.environ.get("kit_github_token")
        or os.environ.get("kit_github_token")
        or ""
    )


def _max_review_rounds() -> int:
    return int(os.environ.get("KIT_MAX_REVIEW_ROUNDS", "2"))


class KitInput(BaseModel):
    quick: bool = False
    research: bool = False
    recall: bool = False


def _repo() -> Repo:
    token = _github_token()
    kind = (
        "ghp_" if token.startswith("ghp_")
        else "github_pat_" if token.startswith("github_pat_")
        else "other" if token
        else "empty"
    )
    print(
        f"[kit] github token diagnostic: length={len(token)} kind={kind}",
        flush=True,
    )
    return Repo(token, _target_repo())


def _session_paths(execution_id: str) -> dict[str, str]:
    shard = f".context/sessions/{execution_id}"
    return {
        "shard": shard,
        "progress": f"{shard}/progress.md",
        "decisions": f"{shard}/decisions.md",
        "issues": f"{shard}/issues.md",
        "memory_id": execution_id,
    }


@workflows.activity()
async def bootstrap() -> dict:
    """Bootstrap: ensure scaffold, load session memory and repo map.

    Returns the generated session id (activities are the place for
    non-determinism; the workflow code above stays deterministic).
    """
    repo = _repo()
    profile = repo.read(".mistral-kit/PROJECT-PROFILE.md")
    scaffold_ok = all(
        repo.read_dir(f"plan/{col}") or repo.read(f"plan/{col}/.gitkeep") is not None
        if col != "draft"
        else bool(repo.read_dir("plan/draft"))
        for col in ("draft", "in-progress", "qa", "complete")
    )
    profiler_ran = False
    if profile is None or not scaffold_ok:
        findings = Specialist("profiler", "TIER_FAST", repo).ask(
            "Interview-free bootstrap: describe the stack in one paragraph and "
            "list the plan board scaffold needs. Then output the PROJECT-PROFILE.md "
            "body only."
        )
        repo.write(".mistral-kit/PROJECT-PROFILE.md", findings, "kit: profiler scaffold")
        for col in ("draft", "in-progress", "qa", "complete"):
            repo.write(f"plan/{col}/.gitkeep", "", f"kit: scaffold {col}")
        repo.write("plan/README.md", "# Plan Board\n", "kit: scaffold board")
        profiler_ran = True
    return {
        "session_id": uuid.uuid4().hex[:16],
        "target_repo": _target_repo(),
        "max_review_rounds": _max_review_rounds(),
        "profile": repo.read(".mistral-kit/PROJECT-PROFILE.md"),
        "repo_map": repo.read(".context/repo-map.md"),
        "legacy_progress": repo.read(".context/progress.md"),
        "legacy_decisions": repo.read(".context/decisions.md"),
        "profiler_ran": profiler_ran,
    }


@workflows.activity()
async def intake(request: str, memory: dict) -> dict:
    """Classify: ambiguity + NONE/LIGHT/DEEP triage, on the router tier."""
    router = Specialist("orchestrator", "TIER_ROUTER")
    prompt = (
        "You are the intake of an orchestrator kit. Given the request, the "
        "repository profile and the session memory, decide:\n"
        "1. is_ambiguous: is any of goal, scope, affected files, constraints "
        "missing AND not inferable from the context below?\n"
        "2. restatement: if ambiguous, restate the request as an explicit spec "
        "(one short paragraph), else empty string.\n"
        "3. triage: NONE (at most one file, no plan), LIGHT (bounded, no plan "
        "card), DEEP (security-sensitive, cross-module or multi-phase).\n"
        "4. security_sensitive: does it touch auth, crypto, input handling or secrets?\n"
        "Reply as JSON: {\"is_ambiguous\": bool, \"restatement\": str, "
        "\"triage\": \"NONE|LIGHT|DEEP\", \"security_sensitive\": bool}\n\n"
        f"Request: {request}\n\nProfile:\n{memory.get('profile')}\n\n"
        f"Memory: {memory.get('legacy_progress')} {memory.get('legacy_decisions')}"
    )
    decision = router.ask(prompt, json_mode=True)
    decision["request"] = request
    return decision


@workflows.activity()
async def explore(spec: dict) -> dict:
    repo = _repo()
    explorer = Specialist("explorer", "TIER_FAST", repo)
    repo_map = repo.read(".context/repo-map.md")
    findings = explorer.ask(
        f"Explore the repository {_target_repo()} at depth 'medium' for this task "
        f"spec. Repo map:\n{repo_map}\n\nTask spec:\n{json.dumps(spec)}\n\n"
        "Report findings as one line per item: `path — finding`."
    )
    return {"findings": findings}


@workflows.activity()
async def plan(spec: dict, findings: dict) -> dict:
    repo = _repo()
    planner = Specialist("planner", "TIER_REASONING", repo)
    plan_body = planner.ask(
        "Turn the findings into a phased plan. Output ONLY the markdown body "
        "with these exact sections: Goal, Success Criteria, Scope, Safety, "
        "Inputs, Outputs, Test Plan, Verification, Edge Cases. Phases are "
        "numbered `## Phase N` under Goal.\n\n"
        f"Task spec:\n{json.dumps(spec)}\n\nFindings:\n{findings['findings']}"
    )
    slug = spec.get("slug") or "plan-1"
    return {"plan_body": plan_body, "slug": slug}


@workflows.activity()
async def board_new(slug: str, plan_body: str, memory_id: str) -> dict:
    result = plan_board.new(_github_token(), _target_repo(), slug, plan_body)
    if result.status == "error":
        return result.to_dict()
    claim = plan_board.claim(
        _github_token(), _target_repo(), "draft", slug, memory_id
    )
    out = result.to_dict()
    out["claim"] = claim.to_dict()
    return out


@workflows.activity()
async def implement_phase(spec: dict, phase: str, slug: str) -> dict:
    repo = _repo()
    developer = Specialist("developer-fixer", "TIER_CODE", repo)
    card = repo.read(f"plan/in-progress/{slug}.md") or repo.read(f"plan/draft/{slug}.md")
    result = developer.ask(
        "Implement exactly this phase of the plan card. Write the changed file "
        "contents in fenced blocks, each preceded by its full path. Never touch "
        "anything outside Scope.\n\n"
        f"Phase: {phase}\n\nCard:\n{card}\n\nTask spec:\n{json.dumps(spec)}"
    )
    return {"implementation": result}


@workflows.activity()
async def test_phase(spec: dict, implementation: dict, slug: str) -> dict:
    tester = Specialist("test-engineer", "TIER_CODE", _repo())
    tests = tester.ask(
        "Write the tests for this implementation as instructed by the card's "
        "Test Plan, and state the exact verification command. Fenced blocks "
        "with full paths.\n\nCard:\n"
        f"{_repo().read(f'plan/in-progress/{slug}.md')}\n\n"
        f"Implementation:\n{implementation['implementation']}"
    )
    return {"tests": tests}


@workflows.activity()
async def review(spec: dict, slug: str, security_sensitive: bool) -> dict:
    repo = _repo()
    card = repo.read(f"plan/in-progress/{slug}.md")
    reviewer = Specialist("code-reviewer", "TIER_REVIEW", repo)
    review = reviewer.ask(
        "Review the change described by this card against its Success "
        "Criteria. Reply with `VERDICT: APPROVED` or `VERDICT: REJECTED` "
        "followed by findings, one per line.\n\nCard:\n" + str(card)
    )
    security_review = None
    if security_sensitive:
        guard = Specialist("security", "TIER_REASONING", repo)
        security_review = guard.ask(
            "Security review of this card: vulnerabilities, threat model "
            "gaps, hardening. `VERDICT: APPROVED` or `VERDICT: REJECTED` with "
            "findings.\n\nCard:\n" + str(card)
        )
    return {
        "review": review,
        "security_review": security_review,
        "approved": "VERDICT: APPROVED" in review
        and (security_review is None or "VERDICT: APPROVED" in security_review),
    }


@workflows.activity()
async def coach(spec: dict, slug: str) -> dict:
    coach = Specialist("comprehension-coach", "TIER_FAST", _repo())
    outcome = coach.ask(
        "Comprehension check for the developer, scaled to the change: NONE, "
        "LIGHT or DEEP, with the questions if not NONE.\n\nCard:\n"
        f"{_repo().read(f'plan/complete/{slug}.md')}"
    )
    return {"coach": outcome}


@workflows.activity()
async def board_move(slug: str, source: str, target: str) -> dict:
    return plan_board.move(_github_token(), _target_repo(), source, target, slug).to_dict()


@workflows.activity()
async def board_release(slug: str, column: str) -> dict:
    return plan_board.claim(_github_token(), _target_repo(), column, slug, "").to_dict()


@workflows.activity()
async def write_memory(execution_id: str, kind: str, content: str) -> None:
    repo = _repo()
    paths = _session_paths(execution_id)
    file = {
        "progress": paths["progress"],
        "decisions": paths["decisions"],
        "issues": paths["issues"],
    }.get(kind)
    if file is None:
        raise ValueError(f"unknown memory kind: {kind}")
    repo.append(file, content, f"kit: {kind}")


@workflows.workflow.define(name="mistral-orchestrator")
class OrchestratorWorkflow(workflows.InteractiveWorkflow):
    @workflows.workflow.entrypoint
    async def run(self, input: KitInput) -> workflows_mistralai.ChatAssistantWorkflowOutput:
        memory = await bootstrap()
        execution_id = memory["session_id"]
        paths = _session_paths(execution_id)
        await workflows_mistralai.send_assistant_message(
            f"Kit session `{execution_id}` su `{memory['target_repo']}` — bootstrap in corso."
        )
        if memory["profiler_ran"]:
            await workflows_mistralai.send_assistant_message(
                "Profiler: scaffold `.mistral-kit/` e `plan/` creato nel repo."
            )

        summary = (
            f"Stack: {str(memory['profile'])[:200]}\n"
            f"Stato: {str(memory['legacy_progress'])[:200]}\n"
        )
        if input.recall:
            await workflows_mistralai.send_assistant_message(
                "Recall (lettura esplicita): " + summary
            )
        else:
            await workflows_mistralai.send_assistant_message(summary)

        await workflows_mistralai.send_assistant_message("Qual è la richiesta di lavoro?")
        chat = await self.wait_for_input(workflows_mistralai.ChatInput())
        request = chat.message[0].text if chat.message else ""

        decision = await intake(request, memory)
        if decision.get("is_ambiguous"):
            await workflows_mistralai.send_assistant_message(
                "Richiesta ambigua — riformulazione:\n\n" + decision["restatement"]
            )
            confirmation = await self.wait_for_input(
                workflows_mistralai.ConfirmationInput(
                    options=[("confirm", "Conferma"), ("rework", "Riformula")],
                    description="Confermi la riformulazione?",
                )
            )
            if confirmation.choice == "rework":
                await workflows_mistralai.send_assistant_message(
                    "Riformula la richiesta e riavvia il workflow."
                )
                return workflows_mistralai.ChatAssistantWorkflowOutput(
                    content=[workflows_mistralai.TextOutput(text="Sessione annullata.")]
                )

        triage = decision.get("triage", "LIGHT")
        spec = {
            "goal": request,
            "restatement": decision.get("restatement", ""),
            "security_sensitive": decision.get("security_sensitive", False),
            "slug": f"plan-{execution_id[:8]}",
        }
        await write_memory(execution_id, "progress", f"request: {request}")
        await write_memory(execution_id, "decisions", f"triage: {triage}")

        if triage == "NONE" or input.quick:
            findings = await explore(spec)
            await workflows_mistralai.send_assistant_message(
                f"Quick path — findings:\n{findings['findings'][:1500]}"
            )
            return workflows_mistralai.ChatAssistantWorkflowOutput(
                content=[workflows_mistralai.TextOutput(text=findings["findings"])]
            )

        findings = await explore(spec)
        planned = await plan(spec, findings)
        board = await board_new(planned["slug"], planned["plan_body"], execution_id)
        if board.get("status") == "error":
            return workflows_mistralai.ChatAssistantWorkflowOutput(
                content=[workflows_mistralai.TextOutput(text=f"Board error: {board}")]
            )
        moved = await board_move(planned["slug"], "draft", "in-progress")
        await workflows_mistralai.send_assistant_message(
            f"Card `{planned['slug']}` creata e claimed. Phases: {moved}"
        )

        rounds = 0
        while rounds < memory["max_review_rounds"]:
            await implement_phase(spec, f"round {rounds + 1}", planned["slug"])
            implementation = {"implementation": "see repo"}
            await test_phase(spec, implementation, planned["slug"])
            verdict = await review(spec, planned["slug"], spec["security_sensitive"])
            if verdict["approved"]:
                break
            rounds += 1
            await write_memory(
                execution_id, "issues", f"review round {rounds}: rejected"
            )
            await workflows_mistralai.send_assistant_message(
                f"Review round {rounds} rifiutata:\n{verdict['review'][:1200]}"
            )

        await board_move(planned["slug"], "in-progress", "qa")
        await board_move(planned["slug"], "qa", "complete")
        coaching = await coach(spec, planned["slug"])
        await board_release(planned["slug"], "complete")
        await write_memory(execution_id, "progress", f"closed: {planned['slug']}")

        closing = (
            f"Card `{planned['slug']}` completata ({memory['max_review_rounds'] - rounds} round di review).\n"
            f"Comprehension: {coaching['coach'][:400]}\n"
            f"Memoria di sessione: {paths['shard']}"
        )
        return workflows_mistralai.ChatAssistantWorkflowOutput(
            content=[workflows_mistralai.TextOutput(text=closing)]
        )
