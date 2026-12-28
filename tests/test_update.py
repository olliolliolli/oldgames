import asyncio
import copy
import json
import sys
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import main  # noqa: E402

FIXTURE = json.loads((Path(__file__).parent/"fixtures/github_release.json").read_text("utf8"))
SHA = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"


class VersionTest(unittest.TestCase):
    def test_compare(self):
        self.assertTrue(main.is_newer("v0.9.3", "0.9.2"))
        self.assertTrue(main.is_newer("0.10.0", "0.9.9"))
        self.assertTrue(main.is_newer("1.0.0", "1.0.0-rc.1"))
        self.assertTrue(main.is_newer("1.0.0-rc.2", "1.0.0-rc.1"))
        self.assertTrue(main.is_newer("1.0.0-rc.10", "1.0.0-rc.2"))
        self.assertFalse(main.is_newer("0.9.2", "0.9.2"))
        self.assertFalse(main.is_newer("v0.9.1", "0.9.2"))
        self.assertFalse(main.is_newer("1.0.0+build.5", "1.0.0"))
        for bad in ("", "latest", "1.2", "v1.x.0"):
            with self.assertRaises(ValueError, msg=bad):
                main.version_key(bad)

    def test_plugin_version_from_package_json(self):
        here = Path(main.__file__).resolve().parent
        self.assertEqual(main.plugin_version(here), json.loads((here/"package.json").read_text("utf8"))["version"])


class ReleaseTest(unittest.TestCase):
    def test_parse_fixture(self):
        r = main.parse_release(FIXTURE)
        self.assertEqual(r["latest"], "0.9.3")
        self.assertEqual(r["url"], "https://github.com/olliolliolli/oldgames/releases/download/v0.9.3/OldGames.zip")
        self.assertEqual(r["sha256"], SHA)
        self.assertIn("Виправлення", r["notes"])

    def test_sha_from_asset_when_no_digest(self):
        data = copy.deepcopy(FIXTURE)
        data["assets"][0]["digest"] = None
        calls = []

        def get(url, limit=0):
            calls.append(url)
            return json.dumps(data).encode() if url == main.UPDATE_API else (SHA.upper()+"  OldGames.zip\n").encode()
        r = main.check_release("0.9.2", get)
        self.assertEqual(r["sha256"], SHA)
        self.assertTrue(r["newer"])
        self.assertEqual(r["current"], "0.9.2")
        self.assertEqual(len(calls), 2)
        self.assertNotIn("sha_url", r)

    def test_no_sha_at_all(self):
        data = copy.deepcopy(FIXTURE)
        data["assets"] = data["assets"][:1]
        data["assets"][0]["digest"] = "sha512:abc"
        r = main.check_release("0.9.3", lambda url, limit=0: json.dumps(data).encode())
        self.assertEqual(r["sha256"], "")
        self.assertFalse(r["newer"])

    def test_bad_releases(self):
        no_asset = copy.deepcopy(FIXTURE)
        no_asset["assets"] = []
        foreign = copy.deepcopy(FIXTURE)
        foreign["assets"][0]["browser_download_url"] = "https://evil.example/OldGames.zip"
        for data in ({}, {"message": "Not Found"}, no_asset, foreign, dict(FIXTURE, tag_name="nightly")):
            with self.assertRaises(ValueError):
                main.parse_release(data)

    def test_error_messages(self):
        self.assertEqual(main.update_error(HTTPError(main.UPDATE_API, 404, "nf", {}, None)), "Релізів OldGames ще немає")
        self.assertIn("обмежив", main.update_error(HTTPError(main.UPDATE_API, 403, "rl", {}, None)))
        self.assertIn("мережею", main.update_error(URLError("Temporary failure in name resolution")))

    def test_gh_get_rejects_foreign_host(self):
        with self.assertRaises(ValueError):
            main.gh_get("https://example.com/x")


class PluginUpdateTest(unittest.TestCase):
    def plugin(self):
        p = main.Plugin()
        p.cache = {}
        return p

    def test_check_update_cached(self):
        p = self.plugin()
        n = []

        def fake(current):
            n.append(1)
            return dict(main.parse_release(FIXTURE), current=current, newer=main.is_newer("0.9.3", current))
        with mock.patch.object(main, "check_release", fake), mock.patch.object(main, "VERSION", "0.9.2"):
            a = asyncio.run(p.check_update())
            b = asyncio.run(p.check_update())
            asyncio.run(p.check_update(True))
        self.assertTrue(a["newer"])
        self.assertEqual(a, b)
        self.assertEqual(len(n), 2)

    def test_check_update_error(self):
        p = self.plugin()

        def boom(current):
            raise URLError("Temporary failure in name resolution")
        with mock.patch.object(main, "check_release", boom):
            with self.assertRaisesRegex(ValueError, "мережею"):
                asyncio.run(p.check_update())


class CatalogRetryTest(unittest.TestCase):
    def test_retries_until_success(self):
        p = main.Plugin()
        p.preview_result = None
        attempts, pauses, events = [], [], []

        async def browse(q, n, order="popular"):
            attempts.append(1)
            if len(attempts) < 4:
                raise OSError("Temporary failure in name resolution")
            return {"rows": [{"key": "a"}], "more": False, "errors": 0}

        async def sleep(t):
            pauses.append(t)

        async def emit(event, *a):
            events.append(event)
        p._browse = browse
        with mock.patch.object(main.asyncio, "sleep", sleep), mock.patch.object(main, "emit", emit):
            result = asyncio.run(p._preview())
        self.assertEqual(pauses, [5, 15, 30])
        self.assertEqual(result["rows"], [{"key": "a"}])
        self.assertEqual(events, ["og_catalog"])

        async def no_network(*a):
            raise AssertionError("мережа не потрібна: каталог уже є")
        p._browse = no_network
        self.assertEqual(asyncio.run(p.search("", 1))["rows"], [{"key": "a"}])
        self.assertIsNone(p.preview_result)


if __name__ == "__main__":
    unittest.main()
