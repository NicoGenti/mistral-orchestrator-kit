"""GitHub repository access for the kit (session memory, repo map, code)."""

from __future__ import annotations


class Repo:
    """Thin wrapper over the target repository.

    Imports PyGithub lazily: workflow modules must stay importable inside the
    workflow sandbox, which cannot load native extension modules.
    """

    def __init__(self, token: str, name: str):
        from github import Github  # type: ignore

        self._repo = Github(token).get_repo(name)
        self.name = name

    def read(self, path: str) -> str | None:
        from github.GithubException import GithubException  # type: ignore

        try:
            return self._repo.get_contents(path).decoded_content.decode("utf-8")
        except GithubException as exc:
            if exc.status == 404:
                return None
            raise

    def read_dir(self, path: str) -> list[str]:
        from github.GithubException import GithubException  # type: ignore

        try:
            files = self._repo.get_contents(path)
        except GithubException as exc:
            if exc.status == 404:
                return []
            raise
        return [f.path for f in (files or [])]

    def write(self, path: str, content: str, message: str) -> None:
        from github.GithubException import GithubException  # type: ignore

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
