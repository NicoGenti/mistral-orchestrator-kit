import os
import unittest
from unittest.mock import patch

import workflows.orchestrator as orchestrator
from workflows.orchestrator import KitInput, resolve_target_repo


class KitInputTests(unittest.TestCase):
    def test_run_inputs_are_optional(self):
        input = KitInput()

        self.assertIsNone(input.request)
        self.assertIsNone(input.target_repo)
        self.assertFalse(input.quick)
        self.assertFalse(input.research)
        self.assertFalse(input.recall)


class TargetRepoTests(unittest.TestCase):
    def test_default_repo_is_used_without_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(
                resolve_target_repo(None), "NicoGenti/mistral-kit-test"
            )

    def test_custom_default_is_the_implicit_allowlist(self):
        env = {"KIT_TARGET_REPO": "NicoGenti/custom-test"}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(
                resolve_target_repo(None), "NicoGenti/custom-test"
            )
            with self.assertRaisesRegex(ValueError, "not allowed"):
                resolve_target_repo("NicoGenti/other-repo")

    def test_explicit_allowlist_allows_additional_repo(self):
        env = {
            "KIT_TARGET_REPO": "NicoGenti/mistral-kit-test",
            "KIT_ALLOWED_REPOS": (
                "NicoGenti/mistral-kit-test, NicoGenti/other-repo"
            ),
        }
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(
                resolve_target_repo("NicoGenti/other-repo"),
                "NicoGenti/other-repo",
            )

    def test_repo_outside_explicit_allowlist_is_rejected(self):
        env = {"KIT_ALLOWED_REPOS": "NicoGenti/mistral-kit-test"}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(ValueError, "not allowed"):
                resolve_target_repo("NicoGenti/other-repo")

    def test_invalid_repo_format_is_rejected(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "owner/repo"):
                resolve_target_repo("https://github.com/NicoGenti/mistral-kit-test")


class BootstrapTests(unittest.IsolatedAsyncioTestCase):
    async def test_bootstrap_resolves_and_uses_requested_repo(self):
        target_repo = "NicoGenti/other-repo"

        class FakeRepo:
            def read(self, path):
                return "profile" if path == ".mistral-kit/PROJECT-PROFILE.md" else None

            def read_dir(self, path):
                return [".gitkeep"]

        with patch.dict(
            os.environ, {"KIT_ALLOWED_REPOS": target_repo}, clear=True
        ), patch.object(
            orchestrator, "_repo", return_value=FakeRepo()
        ) as repo_factory:
            result = await orchestrator.bootstrap(target_repo)

        repo_factory.assert_called_once_with(target_repo)
        self.assertEqual(result["target_repo"], target_repo)
        self.assertFalse(result["profiler_ran"])


if __name__ == "__main__":
    unittest.main()
