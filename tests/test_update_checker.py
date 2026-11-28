import json
import unittest
import update_checker as updater
import wuwa_tappo_companion as app
from pathlib import Path


class FakeResponse:
    def __init__(self, payload):
        self.raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.read_limit = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, limit):
        self.read_limit = limit
        return self.raw[:limit]


class UpdateCheckerTests(unittest.TestCase):
    def test_application_version_and_update_repository_are_configured_together(self):
        root = Path(app.__file__).resolve().parent
        self.assertEqual(app.VERSION, (root / "VERSION.txt").read_text(encoding="utf-8").strip())
        self.assertEqual(app.GITHUB_REPOSITORY, "Mirage0125/WuwaTappoCompanion")
        self.assertGreater(app.UPDATE_CHECK_TIMEOUT_SECONDS, 0)

    def test_application_version_and_update_repository_are_configured_together(self):
        root = Path(app.__file__).resolve().parent
        self.assertEqual(app.VERSION, (root / "VERSION.txt").read_text(encoding="utf-8").strip())
        self.assertEqual(app.GITHUB_REPOSITORY, "Mirage0125/WuwaTappoCompanion")
        self.assertGreater(app.UPDATE_CHECK_TIMEOUT_SECONDS, 0)

    def make_opener(self, payload, seen=None):
        response = FakeResponse(payload)

        def opener(request, timeout):
            if seen is not None:
                seen["url"] = request.full_url
                seen["headers"] = dict(request.header_items())
                seen["timeout"] = timeout
            return response

        return opener, response

    def test_numeric_versions_compare_without_lexicographic_errors(self):
        self.assertTrue(updater.is_newer_version("1.6.10", "1.6.9"))
        self.assertTrue(updater.is_newer_version("v1.7.0", "1.6.99"))
        self.assertFalse(updater.is_newer_version("1.6.2", "1.6.2"))
        self.assertFalse(updater.is_newer_version("1.6", "1.6.0"))
        self.assertTrue(updater.is_newer_version("1.6.7.1", "1.6.7"))
        self.assertFalse(updater.is_newer_version("1.6.7", "1.6.7.1"))

    def test_rejects_non_numeric_or_injected_version_tags(self):
        for value in ("", "latest", "1.6.2-beta", "../main", "1.6.2/extra"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    updater.parse_version(value)

    def test_fetch_latest_release_uses_public_api_and_constructs_trusted_release_url(self):
        seen = {}
        opener, response = self.make_opener({
            "tag_name": "v1.6.3",
            "name": "Wuwa Tappo Companion 1.6.3",
            "html_url": "https://evil.invalid/pretend-release",
            "draft": False,
            "prerelease": False,
        }, seen)
        release = updater.fetch_latest_release(
            "Mirage0125/WuwaTappoCompanion", timeout=3.5, opener=opener
        )
        self.assertEqual(release.version, "1.6.3")
        self.assertEqual(release.tag_name, "v1.6.3")
        self.assertEqual(release.url,
                         "https://github.com/Mirage0125/WuwaTappoCompanion/releases/tag/v1.6.3")
        self.assertEqual(seen["url"],
                         "https://api.github.com/repos/Mirage0125/WuwaTappoCompanion/releases/latest")
        self.assertEqual(seen["timeout"], 3.5)
        self.assertEqual(response.read_limit, updater._MAX_RESPONSE_BYTES + 1)
        self.assertNotIn("Authorization", seen["headers"])
        self.assertEqual(seen["headers"].get("X-github-api-version"), "2026-03-10")
        self.assertEqual(seen["headers"].get("X-github-api-version"), "2026-03-10")

    def test_test_named_release_is_rejected_even_when_github_marks_it_stable(self):
        opener, _ = self.make_opener({
            "tag_name": "v1.6.7.1",
            "name": "TEST — Wuwa Tappo Companion v1.6.7.1",
            "draft": False,
            "prerelease": False,
        })
        with self.assertRaisesRegex(RuntimeError, "Тестовый релиз"):
            updater.fetch_latest_release(
                "Mirage0125/WuwaTappoCompanion", opener=opener
            )

    def test_returns_update_only_when_github_version_is_newer(self):
        opener, _ = self.make_opener({"tag_name": "v1.6.2", "draft": False, "prerelease": False})
        self.assertIsNone(updater.check_for_update("1.6.2", "Mirage0125/WuwaTappoCompanion", opener=opener))

        opener, _ = self.make_opener({"tag_name": "v1.7.0", "draft": False, "prerelease": False})
        release = updater.check_for_update("1.6.2", "Mirage0125/WuwaTappoCompanion", opener=opener)
        self.assertIsNotNone(release)
        self.assertEqual(release.version, "1.7.0")

    def test_rejects_bad_repository_names_before_network_request(self):
        for repository in ("", "owner", "owner/repo/extra", "https://github.com/a/b", "owner/repo?x=1"):
            with self.subTest(repository=repository):
                with self.assertRaises(ValueError):
                    updater.fetch_latest_release(repository, opener=lambda *_a, **_k: self.fail("network called"))

    def test_missing_latest_release_returns_actionable_message(self):
        from urllib.error import HTTPError

        def missing(_request, timeout):
            raise HTTPError("https://api.github.com/repos/owner/repo/releases/latest",
                            404, "Not Found", {}, None)

        with self.assertRaisesRegex(RuntimeError, "стабильный релиз"):
            updater.fetch_latest_release("Mirage0125/WuwaTappoCompanion", opener=missing)

    def test_draft_or_prerelease_is_rejected(self):
        for payload in (
            {"tag_name": "v1.6.3", "draft": True, "prerelease": False},
            {"tag_name": "v1.6.3", "draft": False, "prerelease": True},
        ):
            with self.subTest(payload=payload):
                opener, _ = self.make_opener(payload)
                with self.assertRaises(RuntimeError):
                    updater.fetch_latest_release("Mirage0125/WuwaTappoCompanion", opener=opener)

    def test_invalid_json_and_oversized_response_are_rejected(self):
        opener, _ = self.make_opener(b"not json")
        with self.assertRaises(RuntimeError):
            updater.fetch_latest_release("Mirage0125/WuwaTappoCompanion", opener=opener)

        opener, _ = self.make_opener(b"x" * (updater._MAX_RESPONSE_BYTES + 1))
        with self.assertRaises(RuntimeError):
            updater.fetch_latest_release("Mirage0125/WuwaTappoCompanion", opener=opener)

    def test_network_failure_can_be_handled_by_caller_without_blocking_startup(self):
        def fail(_request, timeout):
            raise TimeoutError("slow network")

        with self.assertRaises(RuntimeError):
            updater.check_for_update("1.6.2", "Mirage0125/WuwaTappoCompanion", opener=fail)


if __name__ == "__main__":
    unittest.main()
