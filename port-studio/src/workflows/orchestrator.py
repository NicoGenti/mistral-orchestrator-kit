"""mistral-orchestrator: the conversational workflow that runs the kit.

Implements port-studio/WORKFLOW.md: intake triage (NONE/LIGHT/DEEP) with
restatement confirmation, explore -> plan -> board -> implement -> test ->
review fan-out, coach, close. Session memory and the plan board live in the
target repository (.context/ and plan/).
"""

from __future__ import annotations

import ast
import difflib
import fnmatch
import json
import os
import re
import uuid
from pathlib import PurePosixPath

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
        "Before reporting, read package.json (or the equivalent manifest), README.md, PROJECT_PROFILE.md if present, and the CI workflow files; never assume frameworks or directories not declared there. "
        "Report findings as one line per item: `path — finding`."
    )
    return {"findings": findings}


@workflows.activity()
async def plan(spec: dict, findings: dict, target_repo: str) -> dict:
    repo = _repo(target_repo)
    planner = Specialist("planner", "TIER_REASONING", repo)
    plan_body = planner.ask(
        "Turn the findings into a phased plan. Output ONLY the markdown body "
        "with these exact level-2 headings, using ## and never #: ## Goal, ## Success Criteria, ## Scope, ## Safety, ## Inputs, ## Outputs, ## Test Plan, ## Verification, ## Edge Cases. Phases are "
        "numbered `## Phase N` under Goal. In Scope list every allowed file "
        "as one repository-relative path or simple glob per line, optionally "
        "prefixed by '- '; use a trailing '/' on directory entries when new files must be created inside them; never add prose, annotations, parentheses or backticks on Scope lines; avoid square brackets in paths; base Scope only on paths confirmed by the findings. Keep explanations in "
        "other sections.\n\n"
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
    spec: dict,
    phase: str,
    slug: str,
    target_repo: str,
    branch: str | None = None,
) -> dict:
    repo = _repo(target_repo)
    branch = branch or f"kit/{slug}"
    card = _read_card(repo, slug)
    patterns = _scope_patterns(card or "")
    if not card or not patterns:
        return {
            "status": "error",
            "error": "card Scope is missing or has no valid paths",
            "implementation": "",
            "branch": branch,
        }
    repo.ensure_branch(branch, base="main")
    needs_listing = any(
        any(char in pattern for char in "*?[") or pattern.endswith("/")
        for pattern in patterns
    )
    available = repo.list_files(ref=branch) if needs_listing else []
    originals = {}
    omitted = []
    originals_chars = 0
    for pattern in patterns:
        paths = (
            [path for path in available if _path_in_scope(path, [pattern])]
            if any(char in pattern for char in "*?[") or pattern.endswith("/")
            else [pattern]
        )
        for path in paths:
            try:
                content = repo.read(path, ref=branch)
            except UnicodeDecodeError:
                # Binary in-scope files (images, fonts) are not editable as
                # text: keep them out of the developer's context.
                continue
            if content is None:
                continue
            if len(content) > 20000 or originals_chars + len(content) > 120000:
                # Over the context budget: the developer can still read the
                # file with repo.read when it actually needs to modify it.
                omitted.append(path)
                continue
            originals[path] = content
            originals_chars += len(content)
    developer = Specialist("developer-fixer", "TIER_CODE", repo)
    result = developer.ask(
        "Implement exactly this phase on the kit branch. Produce minimal, "
        "targeted edits and touch only files matching Scope. Complete file "
        "content is only the transport format: preserve every unrelated line, "
        "do not reformat, and never rewrite an existing file wholesale. The "
        "reviewer will compare Original with Changed and reject unjustified "
        "integral rewrites. Only when the card explicitly requires an integral "
        "rewrite, add `Rewrite-Justification: <path>: <reason>` before its "
        "block. Do not output .context/ or plan/ files; the orchestrator owns "
        "them. For every changed file, output one fenced code block whose info "
        "string is its full repository-relative path, like "
        "````utils/temperature.py — with complete file content inside. Use "
        "four backticks for the outer block and preserve nested fences.\n\n"
        f"Branch: {branch}\nScope patterns:\n" + "\n".join(patterns)
        + "\n\nOriginal in-scope files:\n" + json.dumps(originals)
        + (
            "\n\nIn-scope files omitted from context because over the size budget"
            " (read them with repo.read only if you must modify them): "
            + ", ".join(omitted)
            if omitted
            else ""
        )
        + f"\n\nPhase: {phase}\n\nCard:\n{card}\n\nTask spec:\n{json.dumps(spec)}"
    )
    return {"implementation": result, "branch": branch}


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


def _card_section(card: str, section: str) -> str:
    match = re.search(
        rf"^#{{1,6}}\s+{re.escape(section)}\s*\n(.*?)(?=^#{{1,6}}\s+|\Z)",
        card or "",
        flags=re.MULTILINE | re.DOTALL,
    )
    return match.group(1).strip() if match else ""


def _scope_patterns(card: str) -> list[str]:
    """Read one repo-relative path or simple glob per Scope line."""
    patterns = []
    for raw in _card_section(card, "Scope").splitlines():
        line = raw.strip()
        if line.startswith("###"):
            break
        line = re.sub(r"^[-*]\s+", "", line).strip().strip("`")
        if not line or line.startswith("#") or any(c.isspace() for c in line):
            continue
        patterns.append(line)
    return patterns


def _is_main_only_path(path: str) -> bool:
    return any(path == root or path.startswith(f"{root}/") for root in (".context", "plan"))


def _path_in_scope(path: str, patterns: list[str]) -> bool:
    return any(
        path == pattern
        or (
            path.startswith(pattern)
            if pattern.endswith("/")
            else fnmatch.fnmatchcase(path, pattern)
        )
        for pattern in patterns
    )


def _read_card(repo: Repo, slug: str) -> str | None:
    return repo.read(f"plan/in-progress/{slug}.md", ref="main") or repo.read(
        f"plan/draft/{slug}.md", ref="main"
    )


def _safe_output_path(path: str) -> bool:
    return bool(
        path
        and not path.startswith(("/", "\\"))
        and "\\" not in path
        and ".." not in PurePosixPath(path).parts
        and path != "."
    )


@workflows.activity()
async def apply_files(
    spec: dict,
    outputs: list[dict],
    message: str,
    target_repo: str,
    branch: str | None = None,
) -> dict:
    """Validate every output against Scope, then write to the kit branch."""
    repo = _repo(target_repo)
    slug = str(spec.get("slug") or "")
    branch = branch or (f"kit/{slug}" if slug else "")
    card = _read_card(repo, slug) if slug else None
    patterns = _scope_patterns(card or "")
    validated = []
    for block in outputs:
        path = block["path"]
        if not _safe_output_path(path):
            return {"status": "error", "error": f"refusing unsafe path: {path}"}
        main_only = _is_main_only_path(path)
        if not main_only:
            if not branch.startswith("kit/"):
                return {
                    "status": "error",
                    "error": "implementation files require a kit/<slug> branch",
                }
            if not patterns:
                return {
                    "status": "error",
                    "error": "card Scope is missing or has no valid paths",
                }
            if not _path_in_scope(path, patterns):
                return {
                    "status": "error",
                    "error": f"path outside Scope: {path}",
                }
        validated.append((path, block["content"], main_only))

    written = []
    for path, content, main_only in validated:
        repo.write(path, content, message, branch="main" if main_only else branch)
        written.append(path)
    return {"status": "ok", "written": written}


@workflows.activity()
async def test_phase(
    spec: dict,
    implementation: dict,
    slug: str,
    target_repo: str,
    branch: str | None = None,
) -> dict:
    repo = _repo(target_repo)
    branch = branch or f"kit/{slug}"
    card = _read_card(repo, slug)
    tester = Specialist("test-engineer", "TIER_CODE", repo)
    tests = tester.ask(
        "Write only the tests instructed by the card's Test Plan and Scope on "
        f"branch {branch}. Produce minimal edits, preserve unrelated content, "
        "and state the exact verification command. Every test file is one "
        "fenced code block whose info string is its full path, like "
        "````tests/test_temperature.py — complete file content inside. Use four "
        "backticks for the outer block and preserve nested fences. Do not "
        "output .context/ or plan/ files.\n\nCard:\n"
        f"{card}\n\nImplementation:\n{implementation['implementation']}"
    )
    return {"tests": tests, "branch": branch}


def _is_integral_rewrite(change: dict) -> bool:
    original = change.get("original")
    content = change.get("content")
    if original is None or content is None or original == content:
        return False
    old_lines = original.splitlines()
    new_lines = content.splitlines()
    if max(len(old_lines), len(new_lines)) < 20:
        return False
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    unchanged = sum(block.size for block in matcher.get_matching_blocks())
    return unchanged / max(len(old_lines), len(new_lines)) <= 0.2


def _has_rewrite_justification(path: str, context: str) -> bool:
    return bool(re.search(
        rf"^Rewrite-Justification:\s*{re.escape(path)}\s*:\s*\S+",
        context or "",
        flags=re.IGNORECASE | re.MULTILINE,
    ))


def _pr_changes_error(card: str, changes: list[dict], context: str) -> str | None:
    if not changes:
        return "no changed files in the PR diff"
    patterns = _scope_patterns(card)
    if not patterns:
        return "card Scope is missing or has no valid paths"
    for change in changes:
        path = change["path"]
        previous_path = change.get("previous_path") or path
        if _is_main_only_path(path) or _is_main_only_path(previous_path):
            return f"main-only path in PR diff: {path}"
        if not _path_in_scope(path, patterns) or not _path_in_scope(previous_path, patterns):
            return f"path outside Scope: {path}"
        if change.get("status") != "removed" and change.get("content") is None:
            return f"missing changed file in branch: {path}"
        if _is_integral_rewrite(change) and not _has_rewrite_justification(path, context):
            return f"unjustified integral rewrite: {path}"
        content = change.get("content")
        if content and path.endswith(".py"):
            try:
                ast.parse(content)
            except SyntaxError as exc:
                return f"Python syntax error in {path}:{exc.lineno}: {exc.msg}"
    return None


def _verdict_approved(text: str | None) -> bool:
    """First VERDICT wins; missing or ambiguous output never approves."""
    match = re.search(r"VERDICT:\s*(APPROVED|REJECTED)", text or "", re.IGNORECASE)
    return bool(match and match.group(1).upper() == "APPROVED")


def _format_pr_changes(changes: list[dict]) -> str:
    return "\n\n".join(
        f"### {change['path']}\n"
        f"Status: {change.get('status', 'modified')}\n\n"
        f"Original (main):\n{change.get('original') or ''}\n\n"
        f"Changed (kit branch):\n{change.get('content') or ''}\n\n"
        f"Diff:\n{change.get('patch') or ''}"
        for change in changes
    )


@workflows.activity()
async def review(
    spec: dict,
    slug: str,
    security_sensitive: bool,
    paths: list[str],
    target_repo: str,
    branch: str | None = None,
    implementation: str = "",
) -> dict:
    """Review the actual PR diff; the supplied paths are not authoritative."""
    repo = _repo(target_repo)
    branch = branch or f"kit/{slug}"
    card = _read_card(repo, slug)
    lowered = (card or "").lower()
    if not card or all(
        section not in lowered
        for section in ("goal", "success criteria", "scope", "test plan")
    ):
        return {
            "review": "VERDICT: REJECTED - plan card is empty or lacks its required sections",
            "security_review": None,
            "approved": False,
            "head_sha": None,
            "pr_number": None,
        }

    diff = repo.pull_request_diff(branch, base="main")
    metadata = {"head_sha": diff.get("head_sha"), "pr_number": diff.get("number")}

    def rejected(reason: str) -> dict:
        return {
            "review": f"VERDICT: REJECTED - {reason}",
            "security_review": None,
            "approved": False,
            **metadata,
        }

    changes = diff["files"]
    reason = _pr_changes_error(card, changes, implementation)
    if reason:
        return rejected(reason)

    file_context = _format_pr_changes(changes)
    reviewer = Specialist("code-reviewer", "TIER_REVIEW", repo)
    verdict = reviewer.ask(
        "Review the actual PR diff against main and the card's Success "
        "Criteria. Compare Original with Changed, enforce Scope and minimal "
        "diffs, and reject every unjustified integral rewrite. Cite file:line "
        "for findings. Separate unverified checks from concrete findings. "
        "Reply with `VERDICT: APPROVED` or `VERDICT: REJECTED` followed by "
        "findings, one per line.\n\nCard:\n"
        + str(card)
        + "\n\nPR diff:\n\n"
        + file_context
        + "\n\nImplementation context:\n"
        + implementation
    )
    security_review = None
    if security_sensitive:
        guard = Specialist("security", "TIER_REASONING", repo)
        security_review = guard.ask(
            "Security review of this actual PR diff and card: vulnerabilities, "
            "threat model gaps, hardening. `VERDICT: APPROVED` or "
            "`VERDICT: REJECTED` with findings.\n\nCard:\n"
            + str(card)
            + "\n\nPR diff:\n\n"
            + file_context
        )
    return {
        "review": verdict,
        "security_review": security_review,
        "approved": _verdict_approved(verdict)
        and (security_review is None or _verdict_approved(security_review)),
        **metadata,
    }


@workflows.activity()
async def auto_approve(
    spec: dict,
    slug: str,
    paths: list[str],
    verdicts: list[str],
    target_repo: str,
    branch: str | None = None,
    ci: dict | None = None,
    implementation: str = "",
) -> dict:
    """Arbitrate minor findings only after scope, rewrite and CI gates pass."""
    repo = _repo(target_repo)
    branch = branch or f"kit/{slug}"
    card = _read_card(repo, slug)
    diff = repo.pull_request_diff(branch, base="main")
    metadata = {"head_sha": diff.get("head_sha"), "pr_number": diff.get("number")}

    def rejected(reason: str) -> dict:
        return {
            "review": f"VERDICT: REJECTED - {reason}",
            "approved": False,
            **metadata,
        }

    reason = _pr_changes_error(card or "", diff["files"], implementation)
    if reason:
        return rejected(reason)
    if not ci or ci.get("state") != "success":
        state = ci.get("state") if ci else "missing"
        return rejected(f"CI is not green on {branch}: {state}")
    if ci.get("sha") != diff.get("head_sha"):
        return rejected("CI head does not match the PR head")

    reviewer = Specialist("code-reviewer", "TIER_REVIEW", repo)
    verdict = reviewer.ask(
        "You are the final approval gate after strict review rejections. "
        "The Scope, minimal-diff and CI gates have already passed; never "
        "override them. Re-assess the actual PR diff against the card and "
        "auto-approve only minor, cosmetic, unverified or addressed findings. "
        "Reject concrete blocking defects. Reply with `VERDICT: APPROVED` or "
        "`VERDICT: REJECTED` followed by findings, one per line."
        "\n\nCard:\n"
        + str(card)
        + "\n\nPR diff:\n\n"
        + _format_pr_changes(diff["files"])
        + "\n\nImplementation context:\n"
        + implementation
        + f"\n\nCI state: {ci['state']}\nCI head: {ci.get('sha')}"
        + "\n\nStrict review rounds:\n"
        + "\n".join(f"- {v}" for v in verdicts)
    )
    return {
        "review": verdict,
        "approved": _verdict_approved(verdict),
        **metadata,
    }


@workflows.activity()
async def open_pull_request(slug: str, branch: str, target_repo: str) -> dict:
    repo = _repo(target_repo)
    card = _read_card(repo, slug)
    if not card:
        return {"status": "error", "error": f"card not found for {slug}"}
    goal_lines = _card_section(card, "Goal").splitlines()
    goal = goal_lines[0].strip() if goal_lines else slug
    title = f"kit: {goal}"[:130]
    pull = repo.open_pull_request(branch, title, card, base="main")
    return {
        "status": "ok",
        "number": pull.number,
        "head_sha": pull.head.sha,
        "url": getattr(pull, "html_url", None),
    }


@workflows.activity()
async def merge_pull_request(
    slug: str,
    branch: str,
    target_repo: str,
    approved: bool,
    reviewed_sha: str | None,
    ci: dict,
) -> dict:
    if not approved:
        return {"status": "error", "error": "merge requires an approved review"}
    if ci.get("state") != "success":
        return {"status": "error", "error": "merge requires green CI"}
    if not reviewed_sha or reviewed_sha != ci.get("sha"):
        return {"status": "error", "error": "review and CI heads do not match"}
    try:
        result = _repo(target_repo).merge_pull_request(
            branch, expected_sha=reviewed_sha, base="main"
        )
    except ValueError as exc:
        return {"status": "error", "error": str(exc)}
    if not result["merged"]:
        return {
            "status": "error",
            "error": result.get("message") or "PR merge failed",
        }
    return {"status": "ok", **result}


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
async def ci_status(target_repo: str, branch: str = "main") -> dict:
    """Read the CI state of the requested branch head, not only main."""
    return _repo(target_repo).ci_status(branch=branch)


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

        branch = f"kit/{planned['slug']}"
        written_files: list[str] = []
        review_verdicts: list[str] = []
        implementation_context = ""
        feedback = ""
        last_reason = ""
        approved = False
        reviewed_sha = None
        ci: dict | None = None
        rounds = 0
        while rounds < memory["max_review_rounds"]:
            rounds += 1
            phase = f"round {rounds}" + (f"\n{feedback}" if feedback else "")
            implementation = await implement_phase(
                spec, phase, planned["slug"], target_repo, branch=branch
            )
            if implementation.get("status") == "error":
                return workflows_mistralai.ChatAssistantWorkflowOutput(
                    content=[workflows_mistralai.TextOutput(
                        text=f"Implement error: {implementation['error']}"
                    )]
                )
            implementation_context += implementation["implementation"] + "\n"
            impl_files = _parse_code_blocks(implementation["implementation"])
            if impl_files:
                applied = await apply_files(
                    spec,
                    impl_files,
                    f"kit: implement {planned['slug']} round {rounds}",
                    target_repo,
                    branch=branch,
                )
                if applied.get("status") == "error":
                    feedback = (
                        f"Apply rejected: {applied['error']}\n"
                        "Output only in-Scope paths with minimal edits."
                    )
                    last_reason = f"apply: {applied['error']}"
                    await write_memory(
                        execution_id,
                        "issues",
                        f"apply round {rounds}: {applied['error']}",
                        target_repo,
                    )
                    await workflows_mistralai.send_assistant_message(
                        f"Apply round {rounds} rifiutato: {applied['error']}"
                    )
                    continue
                written_files.extend(
                    path for path in applied["written"] if path not in written_files
                )
                await workflows_mistralai.send_assistant_message(
                    f"Implementati {len(applied['written'])} file su `{branch}`: "
                    f"{', '.join(applied['written'])}"
                )
            tested = await test_phase(
                spec, implementation, planned["slug"], target_repo, branch=branch
            )
            implementation_context += tested["tests"] + "\n"
            test_files = _parse_code_blocks(tested["tests"])
            if test_files:
                applied_tests = await apply_files(
                    spec,
                    test_files,
                    f"kit: tests {planned['slug']} round {rounds}",
                    target_repo,
                    branch=branch,
                )
                if applied_tests.get("status") == "error":
                    feedback = (
                        f"Apply rejected: {applied_tests['error']}\n"
                        "Output only in-Scope paths with minimal edits."
                    )
                    last_reason = f"apply tests: {applied_tests['error']}"
                    await write_memory(
                        execution_id,
                        "issues",
                        f"apply tests round {rounds}: {applied_tests['error']}",
                        target_repo,
                    )
                    await workflows_mistralai.send_assistant_message(
                        f"Apply test round {rounds} rifiutato: "
                        f"{applied_tests['error']}"
                    )
                    continue
                written_files.extend(
                    path
                    for path in applied_tests["written"]
                    if path not in written_files
                )
            pull = await open_pull_request(planned["slug"], branch, target_repo)
            if pull.get("status") == "error":
                return workflows_mistralai.ChatAssistantWorkflowOutput(
                    content=[workflows_mistralai.TextOutput(
                        text=f"PR error: {pull['error']}"
                    )]
                )
            verdict = await review(
                spec,
                planned["slug"],
                spec["security_sensitive"],
                written_files,
                target_repo,
                branch=branch,
                implementation=implementation_context,
            )
            review_verdicts.append(verdict["review"])
            ci = await ci_status(target_repo, branch=branch)
            await workflows_mistralai.send_assistant_message(
                f"CI su `{branch}` di `{target_repo}`: {ci['state']}"
                + (
                    f" (failed: {', '.join(ci['failed'])})"
                    if ci.get("failed")
                    else ""
                )
            )
            head_sha = verdict.get("head_sha")
            if (
                verdict["approved"]
                and ci["state"] == "success"
                and head_sha
                and head_sha == ci.get("sha")
            ):
                approved = True
                reviewed_sha = head_sha
                break
            last_reason = (
                f"review approved={verdict['approved']}, CI {ci['state']}"
                + (f" ({', '.join(ci['failed'])})" if ci.get("failed") else "")
            )
            feedback = (
                f"Review: {verdict['review'][:1500]}\n"
                f"CI on {branch}: {ci['state']} {ci.get('failed')}\n"
                "Fix these findings on the same branch with minimal in-Scope "
                "edits. Never write to main."
            )
            await write_memory(
                execution_id,
                "issues",
                f"round {rounds}: approved={verdict['approved']} "
                f"ci={ci['state']}",
                target_repo,
            )
            await workflows_mistralai.send_assistant_message(
                f"Round {rounds} non superato su `{branch}`:\n"
                f"{verdict['review'][:1200]}"
            )

        if not approved and ci and ci.get("state") == "success":
            auto = await auto_approve(
                spec,
                planned["slug"],
                written_files,
                review_verdicts,
                target_repo,
                branch=branch,
                ci=ci,
                implementation=implementation_context,
            )
            if (
                auto["approved"]
                and auto.get("head_sha")
                and auto.get("head_sha") == ci.get("sha")
            ):
                approved = True
                reviewed_sha = auto["head_sha"]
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

        if not approved:
            await write_memory(
                execution_id,
                "issues",
                f"no merge, gates not green: {planned['slug']}",
                target_repo,
            )
            state = ci.get("state") if ci else "missing"
            detail = f" Ultimo esito: {last_reason}." if last_reason else ""
            return workflows_mistralai.ChatAssistantWorkflowOutput(
                content=[workflows_mistralai.TextOutput(
                    text=(
                        f"Card `{planned['slug']}` non completata: nessun merge "
                        f"su main. Dopo {rounds} round review e CI non sono "
                        f"verdi (CI: {state}).{detail} La card resta in "
                        f"`plan/in-progress/{planned['slug']}.md` e il lavoro "
                        f"resta sul branch `{branch}`."
                    )
                )]
            )

        merged = await merge_pull_request(
            planned["slug"],
            branch,
            target_repo,
            approved=True,
            reviewed_sha=reviewed_sha,
            ci=ci,
        )
        if merged.get("status") == "error":
            await write_memory(
                execution_id,
                "issues",
                f"merge refused: {planned['slug']}: {merged['error']}",
                target_repo,
            )
            return workflows_mistralai.ChatAssistantWorkflowOutput(
                content=[workflows_mistralai.TextOutput(
                    text=(
                        f"Card `{planned['slug']}` non completata: merge "
                        f"rifiutato ({merged['error']}). Main intatto, card in "
                        f"`plan/in-progress/{planned['slug']}.md`, lavoro sul "
                        f"branch `{branch}`."
                    )
                )]
            )

        await workflows_mistralai.send_assistant_message(
            f"PR #{merged['number']} mergiata su main: {merged.get('sha')}"
        )
        await board_move(planned["slug"], "in-progress", "qa", target_repo)
        await board_move(planned["slug"], "qa", "complete", target_repo)
        coaching = await coach(spec, planned["slug"], target_repo)
        await board_release(planned["slug"], "complete", target_repo)
        await write_memory(
            execution_id, "progress", f"closed: {planned['slug']}", target_repo
        )

        closing = (
            f"Card `{planned['slug']}` completata ({rounds} round, PR "
            f"#{merged['number']} mergiata su main).\n"
            f"Comprehension: {coaching['coach'][:400]}\n"
            f"Memoria di sessione: {paths['shard']}"
        )
        return workflows_mistralai.ChatAssistantWorkflowOutput(
            content=[workflows_mistralai.TextOutput(text=closing)]
        )
