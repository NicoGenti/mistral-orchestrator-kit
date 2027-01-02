"""Deterministic plan-board operations (port of the kit's plan-board CLI).

Contract: contracts/board/PLAN-BOARD.md. All operations are pure functions
over a GitHub repository handle; exit contract is expressed as BoardResult:
status "ok" (warnings allowed) or "error" (blocking). Mutations must stay
under the board root ``plan/``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

BOARD_ROOT = "plan"
COLUMNS = ("draft", "in-progress", "qa", "complete")
REQUIRED_SECTIONS = (
    "Goal",
    "Success Criteria",
    "Scope",
    "Safety",
    "Inputs",
    "Outputs",
    "Test Plan",
    "Verification",
    "Edge Cases",
)


@dataclass
class BoardResult:
    status: str  # "ok" | "error"
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "warnings": self.warnings, "error": self.error, **self.data}


def _repo(github_token: str, repo_name: str):
    from github import Github  # type: ignore

    return Github(github_token).get_repo(repo_name)


def _exc():
    from github.GithubException import GithubException  # type: ignore

    return GithubException


def _board_path(column: str, slug: str) -> str:
    if column not in COLUMNS:
        raise ValueError(f"unknown column: {column}")
    if "/" in slug or ".." in slug or slug.startswith("."):
        raise ValueError(f"invalid slug: {slug}")
    return f"{BOARD_ROOT}/{column}/{slug}.md"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _check_card(body: str) -> list[str]:
    warnings: list[str] = []
    lowered = body.lower()
    for section in REQUIRED_SECTIONS:
        if section.lower() not in lowered:
            warnings.append(f"missing section: {section}")
    if "memory:" not in lowered:
        warnings.append("missing memory frontmatter")
    return warnings


def check(github_token: str, repo_name: str) -> BoardResult:
    """Audit board structure and card conformance."""
    result = BoardResult(status="ok")
    repo = _repo(github_token, repo_name)
    for column in COLUMNS:
        try:
            files = repo.get_contents(f"{BOARD_ROOT}/{column}")
            names = [f.path for f in files] if files else []
            result.data[f"{column}"] = names
            for f in files or []:
                result.warnings.extend(
                    f"{f.path}: {w}" for w in _check_card(f.decoded_content.decode("utf-8"))
                )
        except _exc() as exc:
            if exc.status == 404:
                result.warnings.append(f"missing column: {column}")
            else:
                raise
    return result


def new(github_token: str, repo_name: str, slug: str, body: str) -> BoardResult:
    """Create a plan card from a nine-section markdown body."""
    path = _board_path("draft", slug)
    repo = _repo(github_token, repo_name)
    try:
        repo.get_contents(path)
        return BoardResult(status="error", error=f"plan already exists: {path}")
    except _exc():
        pass
    content = "---\n" f"created: {_now()}\n" "---\n\n" + body
    repo.create_file(path, f"plan_board new: {slug}", content, branch="main")
    result = BoardResult(status="ok")
    result.warnings.extend(_check_card(body))
    result.data["path"] = path
    return result


def claim(
    github_token: str,
    repo_name: str,
    column: str,
    slug: str,
    memory: str,
    expected_memory: str | None = None,
) -> BoardResult:
    """Set or release a claim, optionally guarding an exact previous owner."""
    path = _board_path(column, slug)
    repo = _repo(github_token, repo_name)
    file = repo.get_contents(path)
    body = file.decoded_content.decode("utf-8")
    existing = next(
        (line for line in body.splitlines() if line.startswith("memory:")),
        None,
    )
    current = existing.split(":", 1)[1].strip() if existing else ""
    if expected_memory is not None and current != expected_memory:
        return BoardResult(
            status="error",
            error="claim_conflict",
            data={
                "code": "claim_conflict",
                "detail": "card claim changed before the transfer",
                "expected_memory": expected_memory,
                "current_memory": current,
            },
        )
    if memory and expected_memory is None and current not in ("", memory):
        return BoardResult(
            status="error",
            error="claim_conflict",
            data={
                "code": "claim_conflict",
                "detail": f"card claimed by another session: {current}",
                "current_memory": current,
            },
        )
    if not memory:
        updated = "\n".join(
            line for line in body.splitlines() if not line.startswith("memory:")
        )
    else:
        lines = body.splitlines()
        if any(line.startswith("memory:") for line in lines):
            updated = "\n".join(
                f"memory: {memory}" if line.startswith("memory:") else line
                for line in lines
            )
        else:
            updated = body.replace("---\n", f"---\nmemory: {memory}\n", 1)
    repo.update_file(path, f"plan_board claim: {slug}", updated + "\n", file.sha, branch="main")
    return BoardResult(status="ok", data={"memory": memory})


def move(github_token: str, repo_name: str, source: str, target: str, slug: str) -> BoardResult:
    """Promote a plan between columns via rename."""
    if source not in COLUMNS or target not in COLUMNS:
        return BoardResult(status="error", error="unknown column")
    if COLUMNS.index(target) <= COLUMNS.index(source):
        return BoardResult(status="error", error=f"cannot move {source} -> {target}")
    repo = _repo(github_token, repo_name)
    src = _board_path(source, slug)
    dst = _board_path(target, slug)
    file = repo.get_contents(src)
    body = file.decoded_content.decode("utf-8")
    repo.update_file(dst, f"plan_board move: {slug} -> {target}", body, file.sha, branch="main")
    # rename leaves the old path behind; delete it explicitly
    stale = repo.get_contents(src)
    repo.delete_file(src, f"plan_board move: remove {src}", stale.sha, branch="main")
    result = BoardResult(status="ok", data={"from": src, "to": dst})
    result.warnings.extend(_check_card(body))
    return result


def adopt(github_token: str, repo_name: str, column: str, slug: str) -> BoardResult:
    """Normalise a legacy plan file: ensure frontmatter exists."""
    path = _board_path(column, slug)
    repo = _repo(github_token, repo_name)
    file = repo.get_contents(path)
    body = file.decoded_content.decode("utf-8")
    if body.startswith("---\n"):
        return BoardResult(status="ok", data={"path": path, "normalised": False})
    normalised = f"---\ncreated: {_now()}\n---\n\n{body}"
    repo.update_file(path, f"plan_board adopt: {slug}", normalised, file.sha, branch="main")
    result = BoardResult(status="ok", data={"path": path, "normalised": True})
    result.warnings.extend(_check_card(normalised))
    return result
