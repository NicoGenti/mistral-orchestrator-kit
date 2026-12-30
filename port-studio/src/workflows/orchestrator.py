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

DEFAULT_TARGET_REPO = "NicoGenti/mistral-kit-test"


def _default_target_repo() -> str:
    return os.environ.get("KIT_TARGET_REPO", DEFAULT_TARGET_REPO)


def resolve_target_repo(requested: str | None) -> str:
    import re

    target = (requested or _default_target_repo()).strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", target):
        raise ValueError("target_repo must use owner/repo format")

    configured = os.environ.get("KIT_ALLOWED_REPOS")
    allowed = (
        {repo.strip() for repo in configured.split(",") if repo.strip()}
        if configured and configured.strip()
        else {_default_target_repo()}
    )
    if target not in allowed:
        raise ValueError(f"target_repo '{target}' is not allowed by KIT_ALLOWED_REPOS")
    return target


def _github_token() -> str:
    return (
        os.environ.get("kit_github_token")
        or os.environ.get("KIT_GITHUB_TOKEN")
        or ""
    )


def _max_review_rounds() -> int:
    return int(os.environ.get("KIT_MAX_REVIEW_ROUNDS", "2"))


class KitInput(BaseModel):
    quick: bool = False
    research: bool = False
    recall: bool = False
    request: str | None = None
    target_repo: str | None = None


def _repo(target_repo: str) -> Repo:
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
    return Repo(token, target_repo)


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
async def bootstrap(target_repo: str | None) -> dict:
    """Bootstrap: ensure scaffold, load session memory and repo map.

    Returns the generated session id (activities are the place for
    non-determinism; the workflow code above stays deterministic).
    """
    target_repo = resolve_target_repo(target_repo)
    repo = _repo(target_repo)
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
        "target_repo": target_repo,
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
async def explore(spec: dict, target_repo: str) -> dict:
    repo = _repo(target_repo)
    explorer = Specialist("explorer", "TIER_FAST", repo)
    repo_map = repo.read(".context/repo-map.md")
    findings = explorer.ask(
        f"Explore the repository {target_repo} at depth 'medium' for this task "
        f"spec. Repo map:\n{repo_map}\n\nTask spec:\n{json.dumps(spec)}\n\n"
        "Report findings as one line per item: `path — finding`."
    )
    return {"findings": findings}


@workflows.activity()
async def plan(spec: dict, findings: dict, target_repo: str) -> dict:
    repo = _repo(target_repo)
    planner = Specialist("planner", "TIER_REASONING", repo)
    plan_body = planner.ask(
        "Turn the findings into a phased plan. Output ONLY the markdown body "
        "with these exact sections: Goal, Success Criteria, Scope, Safety, "
        "Inputs, Outputs, Test Plan, Verification, Edge Cases. Phases are "
        "numbered `## Phase N` under Goal.\n\n"
        f"Task spec:\n{json.dumps(spec)}\n\nFindings:\n{findings['findings']}"
    )
    slug = spec.get("slug") or "plan-1"
    print(f"[kit] planner output: length={len(plan_body)}", flush=True)
    return {"plan_body": plan_body, "slug": slug}


@workflows.activity()
async def board_new(
    slug: str, plan_body: str, memory_id: str, target_repo: str
) -> dict:
    if not plan_body or not plan_body.strip():
        return {
            "status": "error",
            "error": "planner returned an empty plan body; refusing to create an empty card",
        }
    result = plan_board.new(_github_token(), target_repo, slug, plan_body)
    if result.status == "error":
        return result.to_dict()
    claim = plan_board.claim(
        _github_token(), target_repo, "draft", slug, memory_id
    )
    out = result.to_dict()
    out["claim"] = claim.to_dict()
    return out


@workflows.activity()
async def implement_phase(
    spec: dict, phase: str, slug: str, target_repo: str
) -> dict:
    repo = _repo(target_repo)
    developer = Specialist("developer-fixer", "TIER_CODE", repo)
    card = repo.read(f"plan/in-progress/{slug}.md") or repo.read(f"plan/draft/{slug}.md")
    result = developer.ask(
        "Implement exactly this phase of the plan card. For every file you "
        "create or change, output one fenced code block whose info string is "
        "the file's full path from the repository root, like "
        "````utils/temperature.py — and nothing else inside the block except "
        "the complete file content. Use four backticks for the outer block and "
        "preserve any nested fences. Never touch anything outside Scope.\n\n"
        f"Phase: {phase}\n\nCard:\n{card}\n\nTask spec:\n{json.dumps(spec)}"
    )
    return {"implementation": result}


def _parse_code_blocks(text: str) -> list[dict]:
    import re

    lines = text.splitlines(keepends=True)
    extensions = (".py", ".md", ".ts", ".js", ".json", ".txt", ".toml", ".yml", ".yaml")
    blocks = []
    index = 0
    while index < len(lines):
        match = re.match(
            r"^(?P<fence>`{3,})(?P<info>[^\s`]+)[ \t]*\r?\n?$", lines[index]
        )
        if not match:
            index += 1
            continue
        info = match.group("info")
        if "/" not in info and not info.endswith(extensions):
            index += 1
            continue

        fence = match.group("fence")
        cursor = index + 1
        nested = 0
        closing = None
        while cursor < len(lines):
            line = lines[cursor]
            if re.match(rf"^{re.escape(fence)}[ \t]*\r?\n?$", line):
                if nested == 0:
                    closing = cursor
                    break
                nested -= 1
            elif re.match(rf"^{re.escape(fence)}[^\s`]+", line):
                nested += 1
            cursor += 1

        if closing is None:
            index += 1
            continue
        blocks.append({
            "path": info,
            "content": "".join(lines[index + 1:closing]),
        })
        index = closing + 1
    return blocks


@workflows.activity()
async def apply_files(
    spec: dict, outputs: list[dict], message: str, target_repo: str
) -> dict:
    """Materialize fenced-block files into the repository."""
    repo = _repo(target_repo)
    written = []
    for block in outputs:
        path = block["path"]
        if ".." in path or path.startswith("/"):
            return {"status": "error", "error": f"refusing unsafe path: {path}"}
        repo.write(path, block["content"], message)
        written.append(path)
    return {"status": "ok", "written": written}


@workflows.activity()
async def test_phase(
    spec: dict, implementation: dict, slug: str, target_repo: str
) -> dict:
    tester = Specialist("test-engineer", "TIER_CODE", _repo(target_repo))
    tests = tester.ask(
        "Write the tests for this implementation as instructed by the card's "
        "Test Plan, and state the exact verification command. Every test file "
        "is one fenced code block whose info string is its full path, like "
        "````tests/test_temperature.py — complete file content inside. Use four "
        "backticks for the outer block and preserve any nested fences.\n\nCard:\n"
        f"{_repo(target_repo).read(f'plan/in-progress/{slug}.md')}\n\n"
        f"Implementation:\n{implementation['implementation']}"
    )
    return {"tests": tests}


@workflows.activity()
async def review(
    spec: dict,
    slug: str,
    security_sensitive: bool,
    paths: list[str],
    target_repo: str,
) -> dict:
    repo = _repo(target_repo)
    card = repo.read(f"plan/in-progress/{slug}.md")
    lowered = (card or "").lower()
    if not card or all(
        section not in lowered
        for section in ("goal", "success criteria", "scope", "test plan")
    ):
        return {
            "review": "VERDICT: REJECTED — plan card is empty or lacks its required sections",
            "security_review": None,
            "approved": False,
        }

    import ast

    changed_files = []
    missing = []
    for path in paths:
        content = repo.read(path)
        if content is None:
            missing.append(path)
        else:
            if path.endswith(".py"):
                try:
                    ast.parse(content)
                except SyntaxError as exc:
                    return {
                        "review": (
                            f"VERDICT: REJECTED — Python syntax error in "
                            f"{path}:{exc.lineno}: {exc.msg}"
                        ),
                        "security_review": None,
                        "approved": False,
                    }
            changed_files.append(f"### {path}\n\n{content}")
    if not paths or missing:
        reason = (
            "no changed files supplied"
            if not paths
            else "missing changed files: " + ", ".join(missing)
        )
        return {
            "review": f"VERDICT: REJECTED — {reason}",
            "security_review": None,
            "approved": False,
        }

    file_context = "\n\n".join(changed_files)
    reviewer = Specialist("code-reviewer", "TIER_REVIEW", repo)
    review = reviewer.ask(
        "Review the actual changed files against the card's Success "
        "Criteria. The contents below were read from the repository after "
        "the writes; cite file:line for findings. Assess the supplied code, "
        "do not reject solely because commands cannot be executed, and "
        "separate unverified checks from concrete findings. Reply with "
        "`VERDICT: APPROVED` or `VERDICT: REJECTED` followed by findings, "
        "one per line.\n\nCard:\n"
        + str(card)
        + "\n\nChanged files:\n\n"
        + file_context
    )
    security_review = None
    if security_sensitive:
        guard = Specialist("security", "TIER_REASONING", repo)
        security_review = guard.ask(
            "Security review of these actual changed files and card: "
            "vulnerabilities, threat model gaps, hardening. "
            "`VERDICT: APPROVED` or `VERDICT: REJECTED` with findings."
            "\n\nCard:\n"
            + str(card)
            + "\n\nChanged files:\n\n"
            + file_context
        )
    return {
        "review": review,
        "security_review": security_review,
        "approved": "VERDICT: APPROVED" in review
        and (security_review is None or "VERDICT: APPROVED" in security_review),
    }


@workflows.activity()
async def auto_approve(
    spec: dict,
    slug: str,
    paths: list[str],
    verdicts: list[str],
    target_repo: str,
) -> dict:
    """Final approval gate: a code-review agent arbitrates the strict rounds.

    When every strict review round was rejected, the code-reviewer re-assesses
    the actual changed files against the card and auto-approves when the
    findings are minor, cosmetic, unverified or already addressed. No human
    approval is required to close the card.
    """
    repo = _repo(target_repo)
    card = repo.read(f"plan/in-progress/{slug}.md")
    if not card or not paths:
        return {
            "review": "VERDICT: REJECTED — card or changed files unavailable",
            "approved": False,
        }
    changed_files = []
    for path in paths:
        content = repo.read(path)
        if content is not None:
            changed_files.append(f"### {path}\n\n{content}")
    reviewer = Specialist("code-reviewer", "TIER_REVIEW", repo)
    verdict = reviewer.ask(
        "You are the final approval gate: the strict review rounds below "
        "were all rejected. Re-assess the actual changed files against the "
        "card's Success Criteria and the rejection findings. Auto-approve "
        "with `VERDICT: APPROVED` when the findings are minor, cosmetic, "
        "unverified or already addressed; reject with `VERDICT: REJECTED` "
        "only for concrete blocking defects: broken behavior, security "
        "issues or unmet Success Criteria. Reply with `VERDICT: APPROVED` "
        "or `VERDICT: REJECTED` followed by findings, one per line."
        "\n\nCard:\n"
        + str(card)
        + "\n\nChanged files:\n\n"
        + "\n\n".join(changed_files)
        + "\n\nStrict review rounds:\n"
        + "\n".join(f"- {v}" for v in verdicts)
    )
    return {
        "review": verdict,
        "approved": "VERDICT: APPROVED" in verdict,
    }


@workflows.activity()
async def coach(spec: dict, slug: str, target_repo: str) -> dict:
    coach = Specialist("comprehension-coach", "TIER_FAST", _repo(target_repo))
    outcome = coach.ask(
        "Comprehension check for the developer, scaled to the change: NONE, "
        "LIGHT or DEEP, with the questions if not NONE.\n\nCard:\n"
        f"{_repo(target_repo).read(f'plan/complete/{slug}.md')}"
    )
    return {"coach": outcome}


@workflows.activity()
async def board_move(
    slug: str, source: str, target: str, target_repo: str
) -> dict:
    return plan_board.move(_github_token(), target_repo, source, target, slug).to_dict()


@workflows.activity()
async def board_release(slug: str, column: str, target_repo: str) -> dict:
    return plan_board.claim(_github_token(), target_repo, column, slug, "").to_dict()


@workflows.activity()
async def write_memory(
    execution_id: str, kind: str, content: str, target_repo: str
) -> None:
    repo = _repo(target_repo)
    paths = _session_paths(execution_id)
    file = {
        "progress": paths["progress"],
        "decisions": paths["decisions"],
        "issues": paths["issues"],
    }.get(kind)
    if file is None:
        raise ValueError(f"unknown memory kind: {kind}")
    repo.append(file, content, f"kit: {kind}")


@workflows.activity()
async def ci_status(target_repo: str) -> dict:
    """Read the CI state of the target repo's head commit."""
    return _repo(target_repo).ci_status()


@workflows.workflow.define(name="mistral-orchestrator")
class OrchestratorWorkflow(workflows.InteractiveWorkflow):
    @workflows.workflow.entrypoint
    async def run(self, input: KitInput) -> workflows_mistralai.ChatAssistantWorkflowOutput:
        memory = await bootstrap(input.target_repo)
        target_repo = memory["target_repo"]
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

        request = (input.request or "").strip()
        if not request:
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
        await write_memory(execution_id, "progress", f"request: {request}", target_repo)
        await write_memory(execution_id, "decisions", f"triage: {triage}", target_repo)

        if triage == "NONE" or input.quick:
            findings = await explore(spec, target_repo)
            await workflows_mistralai.send_assistant_message(
                f"Quick path — findings:\n{findings['findings'][:1500]}"
            )
            return workflows_mistralai.ChatAssistantWorkflowOutput(
                content=[workflows_mistralai.TextOutput(text=findings["findings"])]
            )

        findings = await explore(spec, target_repo)
        planned = await plan(spec, findings, target_repo)
        board = await board_new(
            planned["slug"], planned["plan_body"], execution_id, target_repo
        )
        if board.get("status") == "error":
            return workflows_mistralai.ChatAssistantWorkflowOutput(
                content=[workflows_mistralai.TextOutput(text=f"Board error: {board}")]
            )
        moved = await board_move(
            planned["slug"], "draft", "in-progress", target_repo
        )
        await workflows_mistralai.send_assistant_message(
            f"Card `{planned['slug']}` creata e claimed. Phases: {moved}"
        )

        rounds = 0
        written_files = []
        review_verdicts: list[str] = []
        approved = False
        while rounds < memory["max_review_rounds"]:
            implementation = await implement_phase(
                spec, f"round {rounds + 1}", planned["slug"], target_repo
            )
            impl_files = _parse_code_blocks(implementation["implementation"])
            if impl_files:
                applied = await apply_files(
                    spec,
                    impl_files,
                    f"kit: implement {planned['slug']} round {rounds + 1}",
                    target_repo,
                )
                if applied.get("status") == "error":
                    return workflows_mistralai.ChatAssistantWorkflowOutput(
                        content=[workflows_mistralai.TextOutput(
                            text=f"Apply error: {applied['error']}"
                        )]
                    )
                written_files.extend(
                    path for path in applied["written"] if path not in written_files
                )
                await workflows_mistralai.send_assistant_message(
                    f"Implementate {len(applied['written'])} file: {', '.join(applied['written'])}"
                )
            tested = await test_phase(
                spec, implementation, planned["slug"], target_repo
            )
            test_files = _parse_code_blocks(tested["tests"])
            if test_files:
                applied_tests = await apply_files(
                    spec,
                    test_files,
                    f"kit: tests {planned['slug']} round {rounds + 1}",
                    target_repo,
                )
                if applied_tests.get("status") == "error":
                    return workflows_mistralai.ChatAssistantWorkflowOutput(
                        content=[workflows_mistralai.TextOutput(
                            text=f"Apply error: {applied_tests['error']}"
                        )]
                    )
                written_files.extend(
                    path
                    for path in applied_tests["written"]
                    if path not in written_files
                )
            verdict = await review(
                spec,
                planned["slug"],
                spec["security_sensitive"],
                written_files,
                target_repo,
            )
            review_verdicts.append(verdict["review"])
            if verdict["approved"]:
                approved = True
                break
            rounds += 1
            await write_memory(
                execution_id, "issues", f"review round {rounds}: rejected", target_repo
            )
            await workflows_mistralai.send_assistant_message(
                f"Review round {rounds} rifiutata:\n{verdict['review'][:1200]}"
            )

        if not approved:
            auto = await auto_approve(
                spec,
                planned["slug"],
                written_files,
                review_verdicts,
                target_repo,
            )
            if not auto["approved"]:
                await write_memory(
                    execution_id,
                    "issues",
                    f"auto-approve rejected: {planned['slug']}",
                    target_repo,
                )
                return workflows_mistralai.ChatAssistantWorkflowOutput(
                    content=[workflows_mistralai.TextOutput(
                        text=(
                            f"Card `{planned['slug']}` non completata: review non "
                            f"approvata dopo {rounds} round e auto-approvazione "
                            f"da code-review rifiutata. Resta in "
                            f"`plan/in-progress/{planned['slug']}.md`."
                        )
                    )]
                )
            approved = True
            await write_memory(
                execution_id,
                "decisions",
                f"auto-approved by code-review: {planned['slug']}",
                target_repo,
            )
            await workflows_mistralai.send_assistant_message(
                "Auto-approvazione da code-review per "
                f"`{planned['slug']}`:\n{auto['review'][:1200]}"
            )

        ci = await ci_status(target_repo)
        await workflows_mistralai.send_assistant_message(
            f"CI su \`{target_repo}\`: {ci['state']}"
            + (f" — {', '.join(ci['failed'])}" if ci.get("failed") else "")
        )
        if ci["state"] not in ("success", "none"):
            await write_memory(
                execution_id, "issues", f"ci: {ci['state']}", target_repo
            )
            return workflows_mistralai.ChatAssistantWorkflowOutput(
                content=[workflows_mistralai.TextOutput(
                    text=(
                        f"Card \`{planned['slug']}\` non completata: CI "
                        f"{ci['state']}. Verifica i check su \`{target_repo}\` "
                        f"e rilancia il workflow."
                    )
                )]
            )

        await board_move(planned["slug"], "in-progress", "qa", target_repo)
        await board_move(planned["slug"], "qa", "complete", target_repo)
        coaching = await coach(spec, planned["slug"], target_repo)
        await board_release(planned["slug"], "complete", target_repo)
        await write_memory(
            execution_id, "progress", f"closed: {planned['slug']}", target_repo
        )

        closing = (
            f"Card `{planned['slug']}` completata ({rounds + 1} round di review).\n"
            f"Comprehension: {coaching['coach'][:400]}\n"
            f"Memoria di sessione: {paths['shard']}"
        )
        return workflows_mistralai.ChatAssistantWorkflowOutput(
            content=[workflows_mistralai.TextOutput(text=closing)]
        )
