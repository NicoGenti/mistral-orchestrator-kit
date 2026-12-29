"""GitHub repository access for the kit (session memory, repo map, code)."""

from __future__ import annotations

from github import Github  # type: ignore
from github.GithubException import GithubException  # type: ignore


class Repo:
    """Thin wrapper over the target repository."""

    def __init__(self, token: str, name: str):
        self._repo = Github(token).get_repo(name)
        self.name = name

    def read(self, path: str) -> str | None:
        try:
            return self._repo.get_contents(path).decoded_content.decode("utf-8")
        except GithubException as exc:
            if exc.status == 404:
                return None
            raise

    def read_dir(self, path: str) -> list[str]:
        try:
            files = self._repo.get_contents(path)
        except GithubException as exc:
            if exc.status == 404:
                return []
            raise
        return [f.path for f in (files or [])]

    def write(self, path: str, content: str, message: str) -> None:
        try:
            existing = self._repo.get_contents(path)
            self._repo.update_file(
                path, message, content, existing.sha, branch="main"
            )
        except GithubException as exc:
            if exc.status == 404:
                self._repo.create_file(path, message, content, branch="main")
            else:
                raise

    def append(self, path: str, line: str, message: str) -> None:
        current = self.read(path) or ""
        self.write(path, current + line + "\n", message)
