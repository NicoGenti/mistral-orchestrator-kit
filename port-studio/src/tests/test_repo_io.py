import unittest

from workflows.repo_io import _ci_state


class FakeRun:
    def __init__(self, status, conclusion):
        self.status = status
        self.conclusion = conclusion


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


if __name__ == "__main__":
    unittest.main()
