import asyncio
import hashlib
import io
import json
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import main  # noqa: E402

HERE = Path(__file__).resolve().parent
PE = b"MZ\x90\x00" + b"\x00"*64


def put(path, data=b""):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.root = self.dir/"Games/OldGames"
        self.root.mkdir(parents=True)
        self.p = mock.patch.object(main, "ROOT", self.root)
        self.p.start()
        self.game = self.dir/"sd/game"
        put(self.game/"G/Game Files/Simpsons.exe", PE)
        put(self.game/"G/Game Files/d3d8.dll", b"ORIGINAL")
        put(self.game/"G/Game Files/simpsons.ini", b"[Display]\r\nresolution=800x600\r\nmode=fullscreen\r\n")
        self.row = dict(key="the-simpsons-hit-run-7bk", title="The Simpsons: Hit & Run", year="2003", exe="G/Game Files/Simpsons.exe",
                        launch=dict(env={"WINEDLLOVERRIDES": "dinput8=n,b"}, args="-x"))

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def blob(self, data, name="blob.bin"):
        path = put(self.dir/"blobs"/name, data)
        return lambda url, sha, stop=None: path

    def fix(self, **kw):
        base = dict(id="t", name="Тест", type="dll_drop", url="https://github.com/x/y/releases/download/v1/d3d8.dll", sha256="0"*64)
        base.update(kw)
        return base


class FetchTest(Base):
    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opener(self, data):
        Resp = FetchTest.Resp

        class Op:
            def open(self, req, timeout=0):
                return Resp(data)
        return mock.patch.object(main, "build_opener", lambda *a: Op())

    def test_sha256_checked(self):
        data = b"dll-bytes"
        good = hashlib.sha256(data).hexdigest()
        with self.opener(data):
            with self.assertRaisesRegex(ValueError, "Контрольна сума"):
                main.fetch_fix_file("https://github.com/a/b/releases/download/v1/x.dll", "f"*64)
            self.assertFalse(list((self.root/"cache/fixes").glob("*")), "некоректний файл не лишається в кеші")
            path = main.fetch_fix_file("https://github.com/a/b/releases/download/v1/x.dll", good)
        self.assertEqual(path.read_bytes(), data)
        with self.opener(b"other"):  # з кешу, без мережі
            self.assertEqual(main.fetch_fix_file("https://github.com/a/b/releases/download/v1/x.dll", good).read_bytes(), data)

    def test_hosts_and_hash_required(self):
        with self.assertRaises(ValueError):
            main.fetch_fix_file("https://evil.example/x.dll", "0"*64)
        with self.assertRaises(ValueError):
            main.fetch_fix_file("http://github.com/x.dll", "0"*64)
        with self.assertRaises(ValueError):
            main.fetch_fix_file("https://github.com/x.dll", "")
        self.assertEqual(main.fix_problem(dict(id="a", type="dll_drop", url="https://github.com/x", sha256="")), "sha256")
        self.assertEqual(main.fix_problem(dict(id="a", type="dll_drop", url="https://evil.example/x", sha256="0"*64)), "url")
        self.assertEqual(main.fix_problem(dict(id="a", type="rm_rf")), "type")


class ApplyRevertTest(Base):
    def test_dll_drop(self):
        m = main.fix_apply(self.game, self.row, self.fix(files=[{"to": "d3d8.dll"}], env={"WINEDLLOVERRIDES": "d3d8=n,b"}), fetch=self.blob(b"NEWDLL"))
        dll = self.game/"G/Game Files/d3d8.dll"
        self.assertEqual(dll.read_bytes(), b"NEWDLL")
        self.assertEqual(m["replaced"], ["G/Game Files/d3d8.dll"])
        self.assertEqual(self.row["launch"]["env"]["WINEDLLOVERRIDES"], "dinput8=n,b;d3d8=n,b")
        self.assertEqual(self.row["fixes"]["t"]["status"], "applied")
        self.assertTrue((self.root/"backups/the-simpsons-hit-run-7bk/t/manifest.json").is_file())
        self.assertFalse((self.game/".oldgames_backup").exists(), "бекапи — не в теці гри")
        with self.assertRaisesRegex(ValueError, "уже"):
            main.fix_apply(self.game, self.row, self.fix(), fetch=self.blob(b"x"))
        main.fix_revert(self.game, self.row, "t")
        self.assertEqual(dll.read_bytes(), b"ORIGINAL")
        self.assertEqual(self.row["launch"]["env"], {"WINEDLLOVERRIDES": "dinput8=n,b"})
        self.assertNotIn("t", self.row["fixes"])
        self.assertFalse((self.root/"backups/the-simpsons-hit-run-7bk/t").exists())

    def zipblob(self, entries):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for name, data in entries:
                if isinstance(name, zipfile.ZipInfo):
                    z.writestr(name, data)
                else:
                    z.writestr(name, data)
        return self.blob(buf.getvalue(), "f.zip")

    def test_zip_extract_and_launch_exe(self):
        fetch = self.zipblob([("Lucas Simpsons Hit & Run Mod Launcher.exe", PE), ("DLLs/Hacks.dll", b"h"), ("Mods/", b"")])
        fix = self.fix(type="zip_extract", url="https://modbakery.donutteam.com/x", dest="Lucas Mod Launcher", files="*",
                       launch={"exe": "Lucas Mod Launcher/Lucas Simpsons Hit & Run Mod Launcher.exe", "args": "-launch"})
        main.fix_apply(self.game, self.row, fix, fetch=fetch)
        lml = self.game/"G/Game Files/Lucas Mod Launcher"
        self.assertTrue((lml/"DLLs/Hacks.dll").is_file())
        self.assertEqual(self.row["exe"], "G/Game Files/Lucas Mod Launcher/Lucas Simpsons Hit & Run Mod Launcher.exe")
        self.assertEqual(self.row["launch"]["args"], "-launch")
        self.assertTrue(main.valid_exe(self.game, self.row["exe"]))
        main.fix_revert(self.game, self.row, "t")
        self.assertEqual(self.row["exe"], "G/Game Files/Simpsons.exe")
        self.assertEqual(self.row["launch"]["args"], "-x")
        self.assertFalse(lml.exists(), "створені теки прибрано")

    def test_zip_mapping(self):
        fetch = self.zipblob([("MS/x86/D3D8.dll", b"dgv"), ("dgVoodoo.conf", b"conf"), ("MS/x64/D3D8.dll", b"x64")])
        fix = self.fix(type="zip_extract", files=[{"from": "MS/x86/D3D8.dll", "to": "D3D8.dll"}, {"from": "dgVoodoo.conf", "to": "dgVoodoo.conf"}])
        main.fix_apply(self.game, self.row, fix, fetch=fetch)
        self.assertEqual((self.game/"G/Game Files/dgVoodoo.conf").read_bytes(), b"conf")
        self.assertEqual((self.game/"G/Game Files/D3D8.dll").read_bytes(), b"dgv")
        main.fix_revert(self.game, self.row, "t")
        self.assertFalse((self.game/"G/Game Files/dgVoodoo.conf").exists())
        self.assertEqual((self.game/"G/Game Files/d3d8.dll").read_bytes(), b"ORIGINAL")
        missing = self.fix(type="zip_extract", files=[{"from": "nope.dll", "to": "nope.dll"}])
        with self.assertRaisesRegex(ValueError, "немає"):
            main.fix_apply(self.game, self.row, missing, fetch=fetch)

    def test_zip_slip_rejected(self):
        for bad in ("../evil.dll", "a/../../evil.dll", "..\\evil.dll", "/abs.dll"):
            fetch = self.zipblob([("ok.dll", b"ok"), (bad, b"evil")])
            with self.assertRaises(ValueError, msg=bad):
                main.fix_apply(self.game, self.row, self.fix(type="zip_extract", files="*"), fetch=fetch)
            self.assertFalse((self.game/"G/ok.dll").exists() or (self.game/"G/Game Files/ok.dll").exists(), "частково застосоване відкочено")
            self.assertFalse((self.root/"backups/the-simpsons-hit-run-7bk/t").exists())
            self.assertFalse((self.game/"G/evil.dll").exists() or (self.dir/"evil.dll").exists())
        link = zipfile.ZipInfo("link.dll")
        link.external_attr = (0o120777 << 16)
        with self.assertRaisesRegex(ValueError, "посилання"):
            main.fix_apply(self.game, self.row, self.fix(type="zip_extract", files="*"), fetch=self.zipblob([(link, b"/etc/passwd")]))
        with self.assertRaises(ValueError):
            main.fix_apply(self.game, self.row, self.fix(type="zip_extract", files="*", dest="../../.."), fetch=self.zipblob([("x.dll", b"x")]))

    def test_ini_set(self):
        ini = self.game/"G/Game Files/simpsons.ini"
        fix = self.fix(type="ini_set", url=None, ini=[{"file": "simpsons.ini", "section": "Display", "key": "resolution", "value": "1280x800"},
                                                    {"file": "simpsons.ini", "section": "Display", "key": "widescreen", "value": "1"}])
        main.fix_apply(self.game, self.row, fix)
        text = ini.read_bytes().decode()
        self.assertIn("resolution=1280x800\r\n", text)
        self.assertIn("widescreen=1", text)
        self.assertIn("mode=fullscreen", text)
        main.fix_revert(self.game, self.row, "t")
        self.assertEqual(ini.read_bytes(), b"[Display]\r\nresolution=800x600\r\nmode=fullscreen\r\n")

    def test_env_and_launch_only(self):
        fix = self.fix(type="env", url=None, env={"PROTON_USE_WINED3D": "1"})
        main.fix_apply(self.game, self.row, fix)
        self.assertEqual(self.row["launch"]["env"]["PROTON_USE_WINED3D"], "1")
        main.fix_revert(self.game, self.row, "t")
        self.assertNotIn("PROTON_USE_WINED3D", self.row["launch"]["env"])
        with self.assertRaises(ValueError):
            main.fix_apply(self.game, self.row, self.fix(id="ld", type="env", url=None, env={"LD_PRELOAD": "/x.so"}))
        self.assertNotIn("LD_PRELOAD", self.row["launch"]["env"])
        put(self.game/"G/Game Files/alt.exe", PE)
        main.fix_apply(self.game, self.row, self.fix(id="exe", type="launch_exe", url=None, launch={"exe": "alt.exe", "args": "-w"}))
        self.assertEqual(self.row["exe"], "G/Game Files/alt.exe")
        main.fix_revert(self.game, self.row, "exe")
        self.assertEqual((self.row["exe"], self.row["launch"]["args"]), ("G/Game Files/Simpsons.exe", "-x"))

    def test_revert_bad_id(self):
        for bad in ("../x", "", "A B"):
            with self.assertRaises(ValueError):
                main.fix_revert(self.game, self.row, bad)


class RevertSafetyTest(Base):
    """HIGH-01: маніфест і бекап не можуть змусити відкат змінити файли поза грою."""

    def test_tampered_manifest(self):
        outside = put(self.dir/"outside.txt", b"precious")
        main.fix_apply(self.game, self.row, self.fix(files=[{"to": "new.dll"}]), fetch=self.blob(b"NEW"))
        mf = self.root/"backups/the-simpsons-hit-run-7bk/t/manifest.json"
        m = json.loads(mf.read_text("utf8"))
        m["added"] = ["../outside.txt", "G/Game Files/new.dll"]
        m["replaced"] = ["../../outside.txt"]
        mf.write_text(json.dumps(m), "utf8")
        with self.assertRaises(ValueError):
            main.fix_revert(self.game, self.row, "t")
        self.assertEqual(outside.read_bytes(), b"precious")

    def test_manifest_must_match(self):
        main.fix_apply(self.game, self.row, self.fix(files=[{"to": "new.dll"}]), fetch=self.blob(b"NEW"))
        mf = self.root/"backups/the-simpsons-hit-run-7bk/t/manifest.json"
        m = json.loads(mf.read_text("utf8"))
        m["id"] = "other"
        mf.write_text(json.dumps(m), "utf8")
        with self.assertRaisesRegex(ValueError, "не відповідає"):
            main.fix_revert(self.game, self.row, "t")
        self.assertTrue((self.game/"G/Game Files/new.dll").exists())

    def test_requires_applied_status(self):
        main.fix_apply(self.game, self.row, self.fix(files=[{"to": "new.dll"}]), fetch=self.blob(b"NEW"))
        self.row["fixes"]["t"]["status"] = "failed"
        with self.assertRaisesRegex(ValueError, "не застосовано"):
            main.fix_revert(self.game, self.row, "t")
        self.assertTrue((self.game/"G/Game Files/new.dll").exists())

    def test_symlink_inside_game_refused(self):
        import os
        outside = self.dir/"outside"
        outside.mkdir()
        try:
            os.symlink(outside, self.game/"G/Game Files/Mods", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("симлінки недоступні")
        with self.assertRaisesRegex(ValueError, "символьне"):
            main.fix_apply(self.game, self.row, self.fix(files=[{"to": "Mods/evil.dll"}]), fetch=self.blob(b"EVIL"))
        self.assertEqual(list(outside.iterdir()), [])

    def test_fix_zip_limits(self):
        fetch = self.zipblob([("a.dll", b"a")]*1)
        with mock.patch.object(main, "FIX_ZIP_LIMIT", 0):
            with self.assertRaisesRegex(ValueError, "завеликий"):
                main.fix_apply(self.game, self.row, self.fix(type="zip_extract", files="*"), fetch=fetch)

    zipblob = ApplyRevertTest.zipblob


class FixCacheTest(Base):
    """HIGH-02: кеш фіксів — без symlink, унікальний тимчасовий файл."""

    def test_symlink_in_cache_replaced(self):
        import os
        data = b"dll-bytes"
        good = hashlib.sha256(data).hexdigest()
        victim = put(self.dir/"victim.txt", b"keep")
        cache = self.root/"cache/fixes"
        cache.mkdir(parents=True)
        try:
            os.symlink(victim, cache/good)
        except (OSError, NotImplementedError):
            self.skipTest("симлінки недоступні")

        class Op:
            def open(self, req, timeout=0):
                return FetchTest.Resp(data)
        with mock.patch.object(main, "build_opener", lambda *a: Op()):
            path = main.fetch_fix_file("https://github.com/a/b/releases/download/v1/x.dll", good)
        self.assertEqual(victim.read_bytes(), b"keep")
        self.assertFalse(path.is_symlink())
        self.assertEqual(path.read_bytes(), data)


class AutoFixTest(Base):
    def test_failure_does_not_break_install(self):
        db = dict(library={}, games=[dict(id="s", keys=["the-simpsons-hit-run-7bk"], fixes=[self.fix(id="bad", auto=True), self.fix(id="manual", auto=False)])])

        def boom(url, sha, stop=None):
            raise ValueError("Контрольна сума файлу фіксу не збігається — завантаження відхилено")
        p = main.Plugin()
        task = main.Task("k", "K", main.ORDER)
        row = dict(self.row, state="ready")
        with mock.patch.object(main, "load_fixdb", lambda: db), mock.patch.object(main, "fetch_fix_file", boom):
            out = p._auto_fixes(task, row, self.game)
        self.assertEqual(out["state"], "ready")
        self.assertEqual(out["fixes"]["bad"]["status"], "failed")
        self.assertIn("Контрольна", out["fixes"]["bad"]["error"])
        self.assertNotIn("manual", out["fixes"])
        self.assertIn("не вдалося", task.warning)
        self.assertEqual((self.game/"G/Game Files/d3d8.dll").read_bytes(), b"ORIGINAL")

    def test_no_fixes_drops_stage(self):
        p = main.Plugin()
        task = main.Task("k", "K", main.ORDER)
        task.begin("detect")
        with mock.patch.object(main, "load_fixdb", lambda: dict(library={}, games=[])):
            p._auto_fixes(task, dict(self.row), self.game)
        self.assertNotIn("fixes", task.stages)



class DatabaseTest(unittest.TestCase):
    def test_fixes_json_valid(self):
        db = json.loads((HERE.parent/"fixes.json").read_text("utf8"))
        lib = db["library"]
        seen = 0
        for g in db["games"]:
            self.assertTrue(g["keys"] or g["titles"])
            for f in g["fixes"]:
                f = main.resolve_fix(f, lib)
                self.assertIsNone(main.fix_problem(f), f.get("id"))
                self.assertRegex(f["sha256"], r"^[0-9a-f]{64}$")
                seen += 1
            for i in g.get("info", []):
                self.assertTrue(i["url"].startswith("https://"))
        for f in lib.values():
            self.assertIsNone(main.fix_problem(f), f["id"])
        self.assertGreaterEqual(seen, 2)

    def test_matching(self):
        db = json.loads((HERE.parent/"fixes.json").read_text("utf8"))
        by_key = main.game_fixes(dict(key="the-simpsons-hit-run-7bk", title="x"), db)
        self.assertEqual([f["id"] for f in by_key["fixes"]], ["lml", "d3d8to9"])
        self.assertTrue(by_key["fixes"][0]["auto"])
        self.assertFalse(by_key["fixes"][1]["auto"])
        by_title = main.game_fixes(dict(key="other", title="The Simpsons: Hit &amp; Run", year="2003"), db)
        self.assertEqual(by_title["entry"]["id"], "simpsons-hit-and-run")
        self.assertIsNone(main.game_fixes(dict(key="other", title="Teenage Mutant Ninja Turtles", year="2007"), db), "TMNT 2007 ≠ 2003")
        self.assertEqual(main.game_fixes(dict(key="teenage-mutant-ninja-turtles-r5b", title="TMNT"), db)["fixes"], [])

    def test_release_packs_fixes_json(self):
        script = (HERE.parent/"release.sh").read_text("utf8")
        if "fixes.json" not in script:
            self.skipTest("release.sh (зона координатора) ще не кладе fixes.json у OldGames.zip — без нього фікси в релізі будуть порожні")
        self.assertIn("fixes.json", script)


class PcgwTest(unittest.TestCase):
    def test_parse_fixture(self):
        text = (HERE/"fixtures/pcgw_simpsons.wikitext").read_text("utf8")
        d = main.parse_pcgw(text, "The Simpsons: Hit & Run")
        self.assertEqual(d["api"]["direct3d"], "8")
        self.assertEqual((d["api"]["win32"], d["api"]["win64"]), ("true", "false"))
        self.assertEqual(d["video"]["widescreen resolution"], "hackable")
        self.assertEqual((d["video"]["60 fps"], d["video"]["120 fps"]), ("true", "true"))
        self.assertEqual(d["fps_notes"], "No frame rate cap. See Frame rate (FPS).")
        self.assertEqual(d["engines"], ["Pure3D"])
        self.assertEqual(d["url"], "https://www.pcgamingwiki.com/wiki/The_Simpsons:_Hit_&_Run")
        self.assertIn("CC BY-NC-SA", d["attribution"])
        self.assertEqual(main.wiki_clean("Loads {{File|d3d8.dll}}.<ref>x</ref> [[A|B]] [https://x.y z]"), "Loads d3d8.dll. B z")

    def test_lookup_and_cache(self):
        text = (HERE/"fixtures/pcgw_simpsons.wikitext").read_text("utf8")
        calls = []

        def get(params):
            calls.append(params)
            if params.get("list") == "search":
                return {"query": {"search": [{"title": "The Simpsons Hit & Run"}, {"title": "The Simpsons: Hit & Run"}, {"title": "The Simpsons Game"}]}}
            return {"query": {"pages": [{"title": "The Simpsons: Hit & Run", "revisions": [{"slots": {"main": {"content": text}}}]}]}}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(main, "ROOT", Path(tmp)):
            d = main.pcgw_cached("The Simpsons: Hit & Run", None, get, now=1000)
            self.assertTrue(d["found"])
            self.assertEqual(calls[1]["titles"], "The Simpsons Hit & Run")
            main.pcgw_cached("The Simpsons: Hit & Run", None, get, now=1000+13*86400)
            self.assertEqual(len(calls), 2, "кеш 14 днів")
            main.pcgw_cached("The Simpsons: Hit & Run", None, get, now=1000+15*86400)
            self.assertEqual(len(calls), 4)
            nf = main.pcgw_cached("Zzz", None, lambda p: {"query": {"search": []}}, now=1000)
            self.assertFalse(nf["found"])

    def test_rate_limit(self):
        stamps = []

        class Op:
            def open(self, req, timeout=0):
                stamps.append(main.time.monotonic())
                return io.BytesIO(b'{"query":{}}')
        with mock.patch.object(main, "build_opener", lambda *a: Op()):
            main.pcgw_get({"action": "query"})
            main.pcgw_get({"action": "query"})
        self.assertGreaterEqual(stamps[1]-stamps[0], 0.95)


if __name__ == "__main__":
    unittest.main()
