import unittest
from types import SimpleNamespace

from github.GithubException import GithubException

from workflows.repo_io import Repo, _ci_state


class FakeRun:
    def __init__(self, status, conclusion):
        self.status = status
        self.conclusion = conclusion


def commits_page(*shas):
    class FakeCommits:
        def get_page(self, number):
            return [SimpleNamespace(sha=sha) for sha in shas]

    return FakeCommits()


class CiStateTests(unittest.TestCase):
    def test_no_runs(self):
        self.assertEqual(_ci_state([]), "none")

    def test_pending(self):
        self.assertEqual(_ci_state([FakeRun("in_progress", None)]), "pending")

    def test_success(self):
        self.assertEqual(_ci_state([FakeRun("completed", "success")]), "success")

    def test_failure(self):
        self.assertEqual(_ci_state([FakeRun("completed", "failure")]), "failure")

    def test_skipped_counts_as_success(self):
        self.assertEqual(_ci_state([FakeRun("completed", "skipped")]), "success")


class RepoBranchTests(unittest.TestCase):
    def make_repo(self, github_repo):
        repo = Repo.__new__(Repo)
        repo._repo = github_repo
        repo.name = "NicoGenti/mistral-kit-test"
        return repo

    def test_write_updates_on_the_requested_branch(self):
        class FakeGithubRepo:
            def __init__(self):
                self.reads = []
                self.updates = []

            def get_contents(self, path, ref=None):
                self.reads.append((path, ref))
                return SimpleNamespace(sha="blob-sha")

            def update_file(self, path, message, content, sha, branch):
                self.updates.append((path, message, content, sha, branch))

        github_repo = FakeGithubRepo()
        repo = self.make_repo(github_repo)

        repo.write("src/app.py", "print('ok')\n", "kit: test", branch="kit/plan-test")

        self.assertEqual(github_repo.reads, [("src/app.py", "kit/plan-test")])
        self.assertEqual(github_repo.updates[0][4], "kit/plan-test")

    def test_write_creates_on_the_requested_branch(self):
        class FakeGithubRepo:
            def __init__(self):
                self.creates = []

            def get_contents(self, path, ref=None):
                raise GithubException(404)

            def create_file(self, path, message, content, branch):
                self.creates.append((path, message, content, branch))

        github_repo = FakeGithubRepo()
        repo = self.make_repo(github_repo)

        repo.write("src/new.py", "VALUE = 1\n", "kit: test", branch="kit/plan-test")

        self.assertEqual(github_repo.creates[0][3], "kit/plan-test")

    def test_ensure_branch_creates_missing_branch_from_main(self):
        class FakeGithubRepo:
            def __init__(self):
                self.refs = []
                self.queries = []

            def get_commits(self, sha):
                self.queries.append(sha)
                known = () if sha == "kit/plan-test" else ("main-head",)
                return commits_page(*known)

            def create_git_ref(self, ref, sha):
                self.refs.append((ref, sha))

        github_repo = FakeGithubRepo()
        repo = self.make_repo(github_repo)

        sha = repo.ensure_branch("kit/plan-test")

        self.assertEqual(sha, "main-head")
        self.assertEqual(github_repo.queries, ["kit/plan-test", "main"])
        self.assertEqual(
            github_repo.refs, [("refs/heads/kit/plan-test", "main-head")]
        )

    def test_ensure_branch_reuses_an_existing_branch(self):
        class FakeGithubRepo:
            def __init__(self):
                self.refs = []

            def get_commits(self, sha):
                return commits_page("branch-head")

            def create_git_ref(self, ref, sha):
                self.refs.append((ref, sha))

        github_repo = FakeGithubRepo()
        repo = self.make_repo(github_repo)

        self.assertEqual(repo.ensure_branch("kit/plan-test"), "branch-head")
        self.assertEqual(github_repo.refs, [])

    def test_ref_sha_rejects_an_unknown_ref(self):
        class FakeGithubRepo:
            def get_commits(self, sha):
                return commits_page()

        repo = self.make_repo(FakeGithubRepo())

        with self.assertRaisesRegex(ValueError, "unknown ref"):
            repo._ref_sha("kit/missing")

    def test_list_files_reads_the_tree_of_the_requested_ref(self):
        class FakeGithubRepo:
            def __init__(self):
                self.queries = []
                self.trees = []

            def get_commits(self, sha):
                self.queries.append(sha)
                return commits_page("branch-head")

            def get_git_tree(self, sha, recursive=False):
                self.trees.append((sha, recursive))
                return SimpleNamespace(tree=[
                    SimpleNamespace(path="src/app.py", type="blob"),
                    SimpleNamespace(path="src", type="tree"),
                    SimpleNamespace(path="tests/test_app.py", type="blob"),
                ])

        github_repo = FakeGithubRepo()
        repo = self.make_repo(github_repo)

        files = repo.list_files(ref="kit/plan-test")

        self.assertEqual(github_repo.queries, ["kit/plan-test"])
        self.assertEqual(github_repo.trees, [("branch-head", True)])
        self.assertEqual(files, ["src/app.py", "tests/test_app.py"])

    def test_open_pull_request_creates_pr_towards_main(self):
        pull = SimpleNamespace(number=7, head=SimpleNamespace(ref="kit/plan-test", sha="head"))

        class FakeGithubRepo:
            def __init__(self):
                self.created = []

            def get_pulls(self, state, base):
                return []

            def create_pull(self, title, body, head, base):
                self.created.append((title, body, head, base))
                return pull

        github_repo = FakeGithubRepo()
        repo = self.make_repo(github_repo)

        result = repo.open_pull_request(
            "kit/plan-test", "kit: Add conversion", "card body"
        )

        self.assertIs(result, pull)
        self.assertEqual(
            github_repo.created,
            [("kit: Add conversion", "card body", "kit/plan-test", "main")],
        )

    def test_pull_request_diff_compares_main_with_branch(self):
        class FakePull:
            number = 7
            head = SimpleNamespace(ref="kit/plan-test", sha="branch-head")

            def get_files(self):
                return [SimpleNamespace(
                    filename="src/app.py",
                    previous_filename=None,
                    status="modified",
                    patch="@@ -1 +1 @@\n-old\n+new\n",
                )]

        class FakeGithubRepo:
            def get_pulls(self, state, base):
                return [FakePull()]

            def get_contents(self, path, ref=None):
                text = "old\n" if ref == "main" else "new\n"
                return SimpleNamespace(
                    encoding="base64", decoded_content=text.encode()
                )

        repo = self.make_repo(FakeGithubRepo())

        result = repo.pull_request_diff("kit/plan-test")

        self.assertEqual(result["number"], 7)
        self.assertEqual(result["head_sha"], "branch-head")
        self.assertEqual(result["files"][0]["original"], "old\n")
        self.assertEqual(result["files"][0]["content"], "new\n")
        self.assertIn("-old", result["files"][0]["patch"])

    def test_merge_pull_request_enforces_expected_head(self):
        class FakePull:
            number = 7
            head = SimpleNamespace(ref="kit/plan-test", sha="branch-head")

            def __init__(self):
                self.merge_calls = 0

            def merge(self):
                self.merge_calls += 1
                return SimpleNamespace(merged=True, sha="merge-sha", message="merged")

        pull = FakePull()

        class FakeGithubRepo:
            def get_pulls(self, state, base):
                return [pull]

        repo = self.make_repo(FakeGithubRepo())

        result = repo.merge_pull_request("kit/plan-test", expected_sha="branch-head")
        self.assertTrue(result["merged"])
        self.assertEqual(result["sha"], "merge-sha")

        with self.assertRaisesRegex(ValueError, "head"):
            repo.merge_pull_request("kit/plan-test", expected_sha="other-head")
        self.assertEqual(pull.merge_calls, 1)

    def test_ci_status_reads_the_requested_branch_head(self):
        class FakeCommit:
            def get_check_runs(self):
                return [FakeRun("completed", "success")]

        class FakeGithubRepo:
            def __init__(self):
                self.queries = []

            def get_commits(self, sha):
                self.queries.append(sha)
                return commits_page("branch-head")

            def get_commit(self, sha):
                self.sha = sha
                return FakeCommit()

        github_repo = FakeGithubRepo()
        repo = self.make_repo(github_repo)

        result = repo.ci_status(
            timeout_seconds=0, interval_seconds=0, branch="kit/plan-test"
        )

        self.assertEqual(github_repo.queries, ["kit/plan-test"])
        self.assertEqual(github_repo.sha, "branch-head")
        self.assertEqual(result["state"], "success")
        self.assertEqual(result["sha"], "branch-head")


if __name__ == "__main__":
    unittest.main()


class RepoReadTests(unittest.TestCase):
    def make_repo(self, github_repo):
        repo = Repo.__new__(Repo)
        repo._repo = github_repo
        repo.name = "NicoGenti/mistral-kit-test"
        return repo

    def test_read_returns_empty_string_for_empty_files(self):
        class FakeGithubRepo:
            def get_contents(self, path, ref=None):
                return SimpleNamespace(encoding="none", content="")

        repo = self.make_repo(FakeGithubRepo())
        self.assertEqual(repo.read("public/.gitkeep"), "")

    def test_read_returns_none_for_directories(self):
        class FakeGithubRepo:
            def get_contents(self, path, ref=None):
                return [SimpleNamespace(path="public/icon-512.png")]

        repo = self.make_repo(FakeGithubRepo())
        self.assertIsNone(repo.read("public"))

    def test_read_decodes_text_files(self):
        class FakeGithubRepo:
            def get_contents(self, path, ref=None):
                return SimpleNamespace(encoding="base64", decoded_content=b"ciao\n")

        repo = self.make_repo(FakeGithubRepo())
        self.assertEqual(repo.read("src/app.js"), "ciao\n")

    def test_read_missing_file_returns_none(self):
        class FakeGithubRepo:
            def get_contents(self, path, ref=None):
                raise GithubException(404)

        repo = self.make_repo(FakeGithubRepo())
        self.assertIsNone(repo.read("src/missing.js"))

    def test_read_entry_distinguishes_missing_directory_and_file(self):
        class FakeGithubRepo:
            def get_contents(self, path, ref=None):
                if path == "missing":
                    raise GithubException(404)
                if path == "directory":
                    return []
                return SimpleNamespace(
                    encoding="base64", decoded_content=b"text\n"
                )

        repo = self.make_repo(FakeGithubRepo())
        self.assertEqual(repo.read_entry("missing"), ("missing", None))
        self.assertEqual(repo.read_entry("directory"), ("directory", None))
        self.assertEqual(repo.read_entry("file"), ("file", "text\n"))

    def test_read_entry_preserves_binary_decode_errors(self):
        class FakeGithubRepo:
            def get_contents(self, path, ref=None):
                return SimpleNamespace(
                    encoding="base64", decoded_content=b"\x89PNG"
                )

        repo = self.make_repo(FakeGithubRepo())
        with self.assertRaises(UnicodeDecodeError):
            repo.read_entry("public/icon.png")
