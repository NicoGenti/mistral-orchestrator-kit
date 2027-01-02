"""GitHub repository access for the kit (session memory, repo map, code)."""

from __future__ import annotations

import difflib

_CI_FAILING_CONCLUSIONS = {
    "failure", "timed_out", "cancelled", "action_required", "stale",
}


def _ci_state(runs: list) -> str:
    if not runs:
        return "none"
    if any(run.status != "completed" for run in runs):
        return "pending"
    if any(run.conclusion in _CI_FAILING_CONCLUSIONS for run in runs):
        return "failure"
    return "success"


class Repo:
    """Thin wrapper over the target repository.

    Imports PyGithub lazily: workflow modules must stay importable inside the
    workflow sandbox, which cannot load native extension modules.
    """

    def __init__(self, token: str, name: str):
        from github import Github  # type: ignore

        self._repo = Github(token).get_repo(name)
        self.name = name

    def read_entry(self, path: str, ref: str = "main") -> tuple[str, str | None]:
        """Return the entry type and, for text files, its decoded content."""
        from github.GithubException import GithubException  # type: ignore

        try:
            item = self._repo.get_contents(path, ref=ref)
        except GithubException as exc:
            if exc.status == 404:
                return ("missing", None)
            raise
        if isinstance(item, list):
            return ("directory", None)
        if getattr(item, "encoding", "base64") == "none":
            # GitHub reports encoding "none" for empty files.
            return ("file", "")
        return ("file", item.decoded_content.decode("utf-8"))

    def read(self, path: str, ref: str = "main") -> str | None:
        return self.read_entry(path, ref=ref)[1]

    def read_dir(self, path: str) -> list[str]:
        from github.GithubException import GithubException  # type: ignore

        try:
            files = self._repo.get_contents(path)
        except GithubException as exc:
            if exc.status == 404:
                return []
            raise
        return [f.path for f in (files or [])]

    def _ref_sha(self, ref: str) -> str:
        """Resolve a branch or tag name to its head commit SHA.

        The commits endpoint takes the ref as a query parameter, so names
        containing slashes (kit/<slug>) do not depend on URL path quoting.
        """
        from github.GithubException import GithubException  # type: ignore

        try:
            page = self._repo.get_commits(sha=ref).get_page(0)
        except GithubException as exc:
            if exc.status in (404, 422):
                raise ValueError(f"unknown ref: {ref}") from exc
            raise
        if not page:
            raise ValueError(f"unknown ref: {ref}")
        return page[0].sha

    def list_files(self, ref: str = "main") -> list[str]:
        tree = self._repo.get_git_tree(self._ref_sha(ref), recursive=True)
        return [item.path for item in tree.tree if item.type == "blob"]

    def write(
        self, path: str, content: str, message: str, branch: str = "main"
    ) -> None:
        from github.GithubException import GithubException  # type: ignore

        try:
            existing = self._repo.get_contents(path, ref=branch)
            self._repo.update_file(
                path, message, content, existing.sha, branch=branch
            )
        except GithubException as exc:
            if exc.status == 404:
                self._repo.create_file(path, message, content, branch=branch)
            else:
                raise

    def append(
        self, path: str, line: str, message: str, branch: str = "main"
    ) -> None:
        current = self.read(path, ref=branch) or ""
        self.write(path, current + line + "\n", message, branch=branch)

    def ensure_branch(self, branch: str, base: str = "main") -> str:
        try:
            return self._ref_sha(branch)
        except ValueError:
            pass
        base_sha = self._ref_sha(base)
        self._repo.create_git_ref(f"refs/heads/{branch}", base_sha)
        return base_sha

    def _find_pull(self, branch: str, base: str = "main"):
        return next(
            (
                pr
                for pr in self._repo.get_pulls(state="open", base=base)
                if pr.head.ref == branch
            ),
            None,
        )

    def open_pull_request(
        self, branch: str, title: str, body: str, base: str = "main"
    ):
        pull = self._find_pull(branch, base)
        if pull is not None:
            return pull
        return self._repo.create_pull(
            title=title, body=body, head=branch, base=base
        )

    def pull_request_diff(self, branch: str, base: str = "main") -> dict:
        pull = self._find_pull(branch, base)
        if pull is None:
            return {"number": None, "head_sha": None, "files": []}
        files = []
        for changed in pull.get_files():
            path = changed.filename
            previous_path = getattr(changed, "previous_filename", None) or path
            original = self.read(previous_path, ref=base)
            content = self.read(path, ref=branch)
            patch = getattr(changed, "patch", None) or "".join(
                difflib.unified_diff(
                    (original or "").splitlines(keepends=True),
                    (content or "").splitlines(keepends=True),
                    fromfile=f"a/{previous_path}",
                    tofile=f"b/{path}",
                )
            )
            files.append({
                "path": path,
                "previous_path": previous_path,
                "status": getattr(changed, "status", "modified"),
                "original": original,
                "content": content,
                "patch": patch,
            })
        return {
            "number": pull.number,
            "head_sha": pull.head.sha,
            "files": files,
        }

    def merge_pull_request(
        self, branch: str, expected_sha: str, base: str = "main"
    ) -> dict:
        pull = self._find_pull(branch, base)
        if pull is None:
            raise ValueError(f"no open PR for {branch}")
        if pull.head.sha != expected_sha:
            raise ValueError(
                f"PR head {pull.head.sha} does not match expected {expected_sha}"
            )
        result = pull.merge()
        return {
            "merged": bool(result.merged),
            "sha": result.sha,
            "message": result.message,
            "number": pull.number,
        }

    def ci_status(
        self,
        timeout_seconds: int = 600,
        interval_seconds: int = 15,
        branch: str = "main",
    ) -> dict:
        """Return CI state for the requested branch head."""
        import time

        sha = self._ref_sha(branch)
        deadline = time.monotonic() + timeout_seconds
        while True:
            runs = list(self._repo.get_commit(sha).get_check_runs())
            state = _ci_state(runs)
            if state != "pending":
                failed = sorted(
                    {run.name for run in runs if run.conclusion in _CI_FAILING_CONCLUSIONS}
                )
                return {"state": state, "sha": sha, "failed": failed}
            if time.monotonic() >= deadline:
                return {"state": "timeout", "sha": sha, "failed": []}
            time.sleep(interval_seconds)
