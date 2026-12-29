import asyncio
import io
import json
import os
import re
import sys
import tarfile
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import main  # noqa: E402

PE = b"MZ\x90\x00" + b"\x00"*200


def put(path, data=b""):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def exe(path, extra=b"", size=0):
    return put(path, PE + extra + b"\x00"*size)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()


class ClassifyTest(Base):
    def test_preinstalled_zip(self):
        g = self.dir/"game"
        exe(g/"The_Simpsons_Hit_and_Run_Win_Preinstalled_EN/Game Files/Simpsons.exe", size=5000)
        put(g/"The_Simpsons_Hit_and_Run_Win_Preinstalled_EN/Game Files/binkw32.dll")
        put(g/"The_Simpsons_Hit_and_Run_Win_Preinstalled_EN/readme.txt")
        exe(g/"The_Simpsons_Hit_and_Run_Win_Preinstalled_EN/Game Files/DXSETUP.exe")
        info = main.classify(g, "The_Simpsons_Hit_and_Run_Win_Preinstalled_EN.zip")
        self.assertEqual(info["kind"], "game")
        self.assertEqual(info["exe"], "The_Simpsons_Hit_and_Run_Win_Preinstalled_EN/Game Files/Simpsons.exe")
        # без імені архіву — підказка з назви верхньої теки
        self.assertEqual(main.classify(g)["kind"], "game")

    def test_iso_with_inno(self):
        g = self.dir/"game"
        put(g/"TMNT_Win_ISO_EN/readme.txt")
        exe(g/"Disc-1/SETUP.EXE", b"Inno Setup Setup Data (5.5.0) InnoSetupLdrWindow")
        put(g/"Disc-1/SETUP.BIN", b"ArC\x01")
        put(g/"Disc-1/AUTORUN.INF", b"[autorun]\r\nlabel = Teenage Mutant Ninja Turtles 07\r\nopen = Setup.exe\r\n")
        info = main.classify(g, "TMNT_Win_ISO_EN.zip")
        self.assertEqual(info["kind"], "installer")
        self.assertEqual(info["tech"], "inno")
        self.assertEqual(info["installer"], "Disc-1/SETUP.EXE")
        self.assertTrue(main.silent_capable(info["tech"]))

    def test_nsis(self):
        g = self.dir/"game"
        exe(g/"Foo_Win_EN/foo_setup.exe", b"....Nullsoft Install System v2.46....NullsoftInst")
        info = main.classify(g, "Foo_Win_EN.zip")
        self.assertEqual((info["kind"], info["tech"]), ("installer", "nsis"))
        cmd = main.installer_command("nsis", Path("/x/foo_setup.exe"), "foo", Path("/p/drive_c"))
        self.assertEqual(cmd[-1], "/D=C:\\Games\\foo")
        self.assertIn("/S", cmd)

    def test_msi(self):
        g = self.dir/"game"
        put(g/"Bar/Bar.msi", b"\xd0\xcf\x11\xe0")
        info = main.classify(g, "Bar.zip")
        self.assertEqual((info["kind"], info["tech"], info["installer"]), ("installer", "msi", "Bar/Bar.msi"))
        cmd = main.installer_command("msi", Path("/a/Bar.msi"), "bar", Path("/p/drive_c"))
        self.assertEqual(cmd[:2], ["msiexec", "/i"])
        self.assertIn("/qn", cmd)

    def test_installshield_manual(self):
        g = self.dir/"game"
        exe(g/"Disc/setup.exe")
        put(g/"Disc/data1.cab", b"ISc(")
        info = main.classify(g, "Old_Win_ISO.zip")
        self.assertEqual((info["kind"], info["tech"]), ("installer", "installshield"))
        self.assertFalse(main.silent_capable(info["tech"]))

    def test_steam_exe_in_prefix_ignored(self):
        g = self.dir/"game"
        exe(g/"Game_Win_Preinstalled_EN/Game.exe", size=1000)
        put(g/"Game_Win_Preinstalled_EN/game.dll")
        dc = g/"prefix/pfx/drive_c"
        exe(dc/"Program Files (x86)/Steam/steam.exe", size=9000)
        exe(dc/"Program Files (x86)/Windows Media Player/wmplayer.exe")
        exe(dc/"Program Files (x86)/Windows NT/Accessories/wordpad.exe")
        exe(dc/"Program Files/Common Files/x.exe")
        info = main.classify(g)
        self.assertEqual(info["exe"], "Game_Win_Preinstalled_EN/Game.exe")
        self.assertNotIn("steam", json.dumps(info).lower())

    def test_programs_without_steam(self):
        g = self.dir/"game"
        exe(g/"Disc-1/SETUP.EXE")
        dc = g/"prefix/pfx/drive_c"
        exe(dc/"Program Files (x86)/Steam/steam.exe")
        exe(dc/"Program Files (x86)/Windows Media Player/wmplayer.exe")
        exe(dc/"Program Files (x86)/Windows NT/Accessories/wordpad.exe")
        exe(dc/"Program Files (x86)/Konami/TMNT/tmnt.exe")
        exe(dc/"Games/tmnt/TMNT.exe")
        progs = main.list_programs(g)
        self.assertIn("prefix/pfx/drive_c/Program Files (x86)/Konami/TMNT/tmnt.exe", progs)
        self.assertIn("prefix/pfx/drive_c/Games/tmnt/TMNT.exe", progs)
        self.assertIn("Disc-1/SETUP.EXE", progs)
        self.assertFalse([p for p in progs if "steam.exe" in p.lower() or "Windows" in p])
        self.assertFalse(main.valid_exe(g, "prefix/pfx/drive_c/Program Files (x86)/Steam/steam.exe"))
        self.assertFalse(main.valid_exe(g, "../outside.exe"))


class FakeTar:
    """Підміна bsdtar: віддає заздалегідь зібраний tar-потік."""

    def __init__(self, members):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as t:
            for name, data in members:
                ti = tarfile.TarInfo(name)
                ti.size = len(data)
                t.addfile(ti, io.BytesIO(data))
        self.data = buf.getvalue()

    def __call__(self, *a, **kw):
        self.stdout = io.BytesIO(self.data)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def poll(self):
        return 0

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


class UnpackTest(Base):
    def task(self):
        return main.Task("k", "K", main.ORDER)

    def zip(self, entries):
        src = self.dir/"a.zip"
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with zipfile.ZipFile(src, "w") as z:
                for name, data in entries:
                    z.writestr(zipfile.ZipInfo(name), data)
        return src

    def test_backslash_and_duplicates(self):
        src = self.zip([("Game\\Bin\\game.exe", PE), ("Game/readme.txt", b"1"), ("Game/readme.txt", b"2")])
        dest = self.dir/"out"
        dest.mkdir()
        main.unpack(src, dest, self.task())
        self.assertTrue((dest/"Game/Bin/game.exe").is_file())
        self.assertEqual((dest/"Game/readme.txt").read_bytes(), b"1")

    def test_dotdot_rejected(self):
        for bad in ("../evil.exe", "a/../../evil.exe", "..\\evil.exe", "/abs.exe", "C:\\win.exe", "prefix/pfx/x.exe"):
            src = self.zip([(bad, PE)])
            dest = self.dir/("out"+str(abs(hash(bad))))
            dest.mkdir()
            with self.assertRaises(ValueError, msg=bad):
                main.unpack(src, dest, self.task())
            self.assertFalse((self.dir/"evil.exe").exists())

    def test_iso_duplicates_and_removal(self):
        src = self.zip([("TMNT_Win_ISO_EN/Game Files/OGD.iso", b"ISO")])
        dest = self.dir/"out"
        dest.mkdir()
        fake = FakeTar([("SETUP.EXE", PE+b"Inno Setup Setup Data"), ("./SETUP.EXE", b"dup"), ("DATA\\x.bin", b"x"), ("AUTORUN.INF", b"[autorun]\nopen=setup.exe\n")])
        t = self.task()
        with mock.patch.object(main.shutil, "which", return_value="/usr/bin/bsdtar"), mock.patch.object(main.subprocess, "Popen", fake):
            main.unpack(src, dest, t)
        self.assertTrue((dest/"Disc-1/SETUP.EXE").read_bytes().startswith(b"MZ"))
        self.assertTrue((dest/"Disc-1/DATA/x.bin").is_file())
        self.assertFalse((dest/"TMNT_Win_ISO_EN/Game Files/OGD.iso").exists(), "ISO має бути видалено")
        self.assertIn("disc", t.stages)
        self.assertEqual(main.classify(dest, "TMNT_Win_ISO_EN.zip")["installer"], "Disc-1/SETUP.EXE")

    def test_iso_dotdot_rejected(self):
        dest = self.dir/"disc"
        fake = FakeTar([("../evil.exe", PE)])
        with mock.patch.object(main.shutil, "which", return_value="/usr/bin/bsdtar"), mock.patch.object(main.subprocess, "Popen", fake):
            with self.assertRaises(ValueError):
                main.extract_disc(self.dir/"x.iso", dest, self.task())
        self.assertFalse((self.dir/"evil.exe").exists())


class TaskTest(unittest.TestCase):
    def test_weights(self):
        t = main.Task("k", "K", main.ORDER)
        self.assertEqual(sum(main.WEIGHTS.values()), 100)
        t.begin("download")
        t.set(pct=.5)
        self.assertEqual(t.percent, 21)
        t.begin("unpack")
        t.drop("disc", "install")
        t.set(pct=.5)
        self.assertEqual(t.percent, int(100*(43+10)/70))
        before = t.percent
        t.begin("detect")
        self.assertGreaterEqual(t.percent, before)
        t.begin("steam")
        self.assertLessEqual(t.percent, 99)
        t.finish()
        self.assertEqual(t.percent, 100)
        snap = t.snapshot()
        self.assertEqual([s["id"] for s in snap["stages"]], ["download", "unpack", "detect", "fixes", "steam"])
        self.assertTrue(all(s["state"] == "done" for s in snap["stages"]))

    def test_local_import_and_error(self):
        t = main.Task("k", "K", main.ORDER[1:])
        self.assertEqual(t.stage, "unpack")
        t.set(pct=1)
        t.finish(error="збій")
        self.assertLess(t.percent, 100)
        self.assertEqual(t.snapshot()["stages"][0]["state"], "error")


class MigrationTest(Base):
    def tmnt(self):
        g = self.dir/"tmnt-z8c"
        exe(g/"Disc-1/SETUP.EXE", b"Inno Setup Setup Data (5.5.0)")
        put(g/"Disc-1/SETUP.BIN", b"ArC")
        put(g/"prefix/pfx/system.reg", b'WINE REGISTRY Version 2\n\n[Software\\\\Wow6432Node\\\\Microsoft\\\\Windows\\\\CurrentVersion\\\\Uninstall\\\\{844FFFE4}] 1\n"DisplayName"="Wine Mono Windows Support"\n"InstallLocation"=""\n"Publisher"="The Wine Project"\n')
        exe(g/"prefix/pfx/drive_c/Program Files (x86)/Steam/steam.exe")
        return g, dict(key="tmnt-z8c", title="TMNT", exe="Disc-1/SETUP.EXE", appid=4282586681, artwork=4282586681, artRevision=2)

    def test_setup_exe_needs_install(self):
        g, row = self.tmnt()
        self.assertTrue(main.migrate_row(row, g))
        self.assertEqual(row["state"], "needs_install")
        self.assertEqual(row["installer"], "Disc-1/SETUP.EXE")
        self.assertEqual(row["tech"], "inno")
        self.assertEqual(row["exe"], "")
        self.assertFalse(main.migrate_row(row, g), "повторна міграція нічого не змінює")

    def test_already_installed_detected(self):
        g, row = self.tmnt()
        dc = g/"prefix/pfx/drive_c"
        exe(dc/"Games/tmnt-z8c/TMNT.exe", size=20000)
        exe(dc/"Games/tmnt-z8c/unins000.exe", size=90000)
        reg = g/"prefix/pfx/system.reg"
        reg.write_bytes(reg.read_bytes()+b'\n[Software\\\\Wow6432Node\\\\Microsoft\\\\Windows\\\\CurrentVersion\\\\Uninstall\\\\TMNT_is1] 1\n"DisplayIcon"="C:\\\\Games\\\\tmnt-z8c\\\\tmnt.exe"\n"InstallLocation"="C:\\\\Games\\\\tmnt-z8c\\\\"\n')
        self.assertTrue(main.migrate_row(row, g))
        self.assertEqual(row["state"], "ready")
        self.assertEqual(row["exe"], "prefix/pfx/drive_c/Games/tmnt-z8c/TMNT.exe")

    def test_lnk_detection(self):
        g, row = self.tmnt()
        dc = g/"prefix/pfx/drive_c"
        exe(dc/"Ubisoft/TMNT/TMNT.exe")
        put(dc/"users/Public/Desktop/TMNT.lnk", b"L\x00\x00\x00junk" + "C:\\Ubisoft\\TMNT\\TMNT.exe".encode("utf-16-le") + b"\x00\x00")
        self.assertEqual(main.find_installed(g, "tmnt-z8c"), ["prefix/pfx/drive_c/Ubisoft/TMNT/TMNT.exe"])

    def test_ready_game_stays(self):
        g = self.dir/"simpsons"
        exe(g/"S_Win_Preinstalled_EN/Game Files/Simpsons.exe")
        row = dict(key="simpsons", exe="S_Win_Preinstalled_EN/Game Files/Simpsons.exe")
        main.migrate_row(row, g)
        self.assertEqual(row["state"], "ready")


class LaunchTest(Base):
    def test_plan(self):
        g = self.dir/"s"
        exe(g/"G/Simpsons.exe")
        exe(g/"Disc/setup.exe")
        db = dict(default="Gone", games=dict(s=dict(key="s", exe="G/Simpsons.exe", appid=123, version="", launch=dict(env={"PROTON_USE_WINED3D": "1"}, args="-launch"))))
        avail = {"GE-Proton11-20": Path("/p/ge/proton"), "Proton - Experimental": Path("/p/exp/proton")}
        plan = main.launch_plan(db, "s", g, avail, base_env={})
        self.assertEqual(plan["mode"], "game")
        self.assertTrue(plan["fallback"])
        self.assertEqual(plan["proton"], "Proton - Experimental")
        self.assertEqual(plan["env"]["SteamAppId"], "123")
        self.assertEqual(plan["env"]["PROTON_USE_WINED3D"], "1")
        self.assertEqual(plan["argv"][1:2], ["waitforexitandrun"])
        self.assertEqual(plan["argv"][-1], "-launch")
        # уже задані Steam значення не перезаписуються
        self.assertNotIn("SteamGameId", main.launch_plan(db, "s", g, avail, base_env={"SteamGameId": "999"})["env"])
        db["games"]["s"].update(state="needs_install", installer="Disc/setup.exe")
        self.assertEqual(main.launch_plan(db, "s", g, avail, base_env={})["mode"], "installer")
        with self.assertRaises(ValueError):
            main.launch_plan(db, "s", g, {}, base_env={})

    def test_env_validation(self):
        self.assertEqual(main.parse_env("PROTON_USE_WINED3D=1 WINE_CPU_TOPOLOGY=2:0,1"), {"PROTON_USE_WINED3D": "1", "WINE_CPU_TOPOLOGY": "2:0,1"})
        for bad in ("LD_PRELOAD=/x.so", "PATH=/tmp", "1BAD=1", "NOEQUALS"):
            with self.assertRaises(ValueError, msg=bad):
                main.parse_env(bad)

    def test_play_script_self_contained(self):
        s = main.play_script("tmnt-z8c")
        self.assertIn("oldgames-run.py", s)
        self.assertNotIn("homebrew", s)


class UninstallTest(Base):
    def setUp(self):
        super().setUp()
        self.root = self.dir/"Games/OldGames"
        self.root.mkdir(parents=True)
        self.steam = self.dir/"Steam"
        self.patches = [mock.patch.object(main, "ROOT", self.root), mock.patch.object(main, "DB", self.root/"library.json"),
                        mock.patch.object(main, "STEAM", self.steam), mock.patch.object(main, "drives", lambda: {"internal": self.root})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        super().tearDown()

    def plugin(self, games):
        p = main.Plugin()
        p.db = dict(default="", games=games, favorites={})
        p.job = p.task = None
        p.artcache = {}
        return p

    def test_bad_key(self):
        for k in ("../x", "a/b", "..", ""):
            with self.assertRaises(ValueError):
                main.game_dir({"disk": "internal"}, k)
        p = self.plugin({"../x": {"key": "../x"}})
        with self.assertRaises(ValueError):
            asyncio.run(p.uninstall("../x"))

    def test_symlink_dir_refused(self):
        outside = self.dir/"precious"
        put(outside/"keep.txt", b"1")
        try:
            os.symlink(outside, self.root/"game", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("симлінки недоступні")
        with self.assertRaises(ValueError):
            main.game_dir({"disk": "internal"}, "game")
        p = self.plugin({"game": {"key": "game", "disk": "internal"}})
        with self.assertRaises(ValueError):
            asyncio.run(p.uninstall("game"))
        self.assertTrue((outside/"keep.txt").exists())
        self.assertIn("game", p.db["games"])

    def test_full_removal_with_saves(self):
        g = self.root/"tmnt"
        exe(g/"Disc-1/SETUP.EXE")
        put(g/"prefix/pfx/drive_c/users/steamuser/Documents/TMNT/save1.dat", b"save")
        put(g/"prefix/pfx/drive_c/users/steamuser/AppData/Roaming/Microsoft/junk", b"j")
        put(g/"Disc-1/art/SaveGame.pag", b"ui")  # ресурс гри, не збереження
        put(self.root/"play-tmnt", b"#!/bin/sh")
        put(self.root/"tmnt-icon.png", b"png")
        put(self.root/"play-other", b"#!/bin/sh")
        grid = self.steam/"userdata/1/config/grid"
        for suf in ("p.png", ".png", "_hero.png", "_logo.png"):
            put(grid/f"42{suf}", b"x")
        put(grid/"43p.png", b"other")
        put(self.steam/"steamapps/shadercache/42/cache.bin", b"c")
        put(self.steam/"steamapps/compatdata/42/pfx/user.reg", b"steam prefix")
        put(self.steam/"userdata/1/config/shortcuts.vdf", vdf([(42, str(self.root/"play-tmnt")), (43, "/usr/bin/other")]))
        main.write_marker(g, "tmnt")
        p = self.plugin({"tmnt": {"key": "tmnt", "title": "TMNT", "disk": "internal", "appid": 42}})
        plan = asyncio.run(p.uninstall_plan("tmnt"))
        self.assertGreater(plan["total"], 0)
        self.assertEqual(plan["saves"], ["prefix/pfx/drive_c/users/steamuser/Documents/TMNT/save1.dat"])
        r = asyncio.run(p.uninstall("tmnt", True))
        self.assertFalse(g.exists())
        self.assertFalse((self.root/"play-tmnt").exists())
        self.assertFalse((grid/"42p.png").exists())
        self.assertFalse((self.steam/"steamapps/shadercache/42").exists())
        self.assertTrue((grid/"43p.png").exists())
        self.assertTrue((self.root/"play-other").exists())
        self.assertNotIn("tmnt", p.db["games"])
        with zipfile.ZipFile(r["saves"]) as z:
            self.assertEqual(z.namelist(), ["prefix/pfx/drive_c/users/steamuser/Documents/TMNT/save1.dat"])
        self.assertNotIn("tmnt", json.loads((self.root/"library.json").read_text())["games"])
        self.assertTrue(r["steam_owned"])
        self.assertTrue((self.steam/"steamapps/compatdata/42/pfx/user.reg").exists(), "compatdata Steam не чіпаємо ніколи")


def vdf(entries):
    """Синтетичний бінарний shortcuts.vdf: [(appid, exe)]."""
    out = b"\x00shortcuts\x00"
    for i, (appid, exe) in enumerate(entries):
        out += b"\x00"+str(i).encode()+b"\x00"
        out += b"\x02appid\x00"+int(appid).to_bytes(4, "little")
        out += b"\x01AppName\x00Game\x00"
        out += b"\x01Exe\x00"+('"'+exe+'"').encode()+b"\x00"
        out += b"\x08"
    return out+b"\x08\x08"


class FakeResponse(io.BytesIO):
    headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class PathsTest(unittest.TestCase):
    """Вимога «одна тека»: усе, що створює плагін, лежить у ROOT або в <носій>/Games/OldGames."""

    def test_source_home_paths(self):
        src = (Path(main.__file__)).read_text("utf8")
        uses = sorted(set(re.findall(r'HOME/("[^"]*"|\w+)', src)))
        # ROOT, Steam (лише читання/прибирання власних обкладинок), ~/Downloads (лише читання), стара тека tools (міграція)
        self.assertEqual(uses, ['".local/share/Steam"', '"Downloads"', '"Games"', 'LEGACY_TOOLS'])

    def test_reserved_keys(self):
        for k in ("tools", "saves", "cache", "logs", "tmp", "tmpabc", "_old", "play-x", "backups"):
            with self.assertRaises(ValueError, msg=k):
                main.check_key(k)

    def test_full_cycle_stays_inside(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home, sd, systmp = base/"home", base/"sd", base/"systmp"
            root = home/"Games/OldGames"
            steam = home/".local/share/Steam"
            sdroot = sd/"Games/OldGames"
            for d in (systmp, steam/"userdata/1/config/grid", sdroot):
                d.mkdir(parents=True)
            exe(home/main.LEGACY_TOOLS/"usr/bin/megadl")
            put(steam/"compatibilitytools.d/GE-Proton11-20/proton", b"#!/bin/sh")
            with zipfile.ZipFile(put(home/"Downloads/G_Win_Preinstalled_EN.zip"), "w") as z:
                z.writestr("G_Win_Preinstalled_EN/Game/g.exe", PE)
                z.writestr("G_Win_Preinstalled_EN/Game/g.dll", b"d")
            before = {p for p in base.rglob("*")}
            patches = [mock.patch.object(main, "HOME", home), mock.patch.object(main, "ROOT", root), mock.patch.object(main, "DB", root/"library.json"),
                       mock.patch.object(main, "RUNNER", root/"oldgames-run.py"), mock.patch.object(main, "STEAM", steam),
                       mock.patch.object(main, "drives", lambda: {"internal": root, str(sd): sdroot}),
                       mock.patch.object(main.tempfile, "tempdir", str(systmp)),
                       mock.patch.object(main, "fetch", lambda url: FakeResponse(b"\x89PNG....")),
                       mock.patch.object(main.Plugin, "_preview", lambda self: asyncio.sleep(0))]
            for x in patches:
                x.start()
            try:
                async def flow():
                    p = main.Plugin()
                    await p._main()
                    for key, disk in (("g", str(sd)), ("h", "internal")):
                        p.items[key] = dict(key=key, title=key.upper(), pic="https://oldgamesdownload.com/wp-content/uploads/a.webp")
                        await p.install(key, "", "G_Win_Preinstalled_EN.zip", "", disk)
                        while p.job:
                            if p.task.stage == "steam":
                                await p.steam_done(p.task.id)
                            await asyncio.sleep(.02)
                        self.assertIsNone(p.task.error, p.task.status)
                        g = p.db["games"][key]
                        self.assertEqual(g["state"], "ready")
                        await p.shortcut(key, 70+len(key))
                        await p.launch(key, g["exe"])
                        await p.set_launch(key, "PROTON_USE_WINED3D=1", "-x")
                        await p.decorated(key, 70+len(key), "iVBORw0KGgo=")
                        await p.image("https://oldgamesdownload.com/wp-content/uploads/a.webp")
                        await p.state()
                    folder = main.game_dir(p.db["games"]["g"], "g")
                    put(folder/"prefix/pfx/drive_c/users/steamuser/Saved Games/G/s.sav", b"s")
                    await p.uninstall_plan("g")
                    r = await p.uninstall("g", True)
                    self.assertTrue(Path(r["saves"]).is_relative_to(root))
                    return p
                asyncio.run(flow())
            finally:
                for x in patches:
                    x.stop()
            new = [p for p in base.rglob("*") if p not in before and p.is_file()]
            outside = [str(p) for p in new if not (p.is_relative_to(root) or p.is_relative_to(sdroot))]
            self.assertEqual(outside, [])
            self.assertEqual(list(systmp.iterdir()), [], "системна тимчасова тека не використовується")
            self.assertTrue((root/"tools/usr/bin/megadl").is_file())
            self.assertFalse((home/".local/share/OldGames").exists(), "стару теку tools прибрано")
            self.assertTrue((sdroot/"h").exists() is False and (root/"h").is_dir())
            self.assertFalse((sdroot/"g").exists())


class ImportTest(Base):
    def mk(self, name, entries):
        path = self.dir/name
        with zipfile.ZipFile(path, "w") as z:
            for n, d in entries:
                z.writestr(n, d)
        return path

    def test_zip_inspect(self):
        game = self.mk("The_Simpsons_Hit_and_Run_Win_Preinstalled_EN.zip", [("The_Simpsons_Hit_and_Run_Win_Preinstalled_EN/Game Files/Simpsons.exe", PE)])
        plugin = self.mk("OldGames-0.8.0.zip", [("OldGames/plugin.json", b"{}"), ("OldGames/main.py", b""), ("OldGames/dist/index.js", b""), ("OldGames/bin/tool.exe", PE)])
        build = self.mk("poe-build.zip", [("build.json", b"{}"), ("notes.txt", b"")])
        code = self.mk("HelixSR-Manager.zip", [("HelixSR/package.json", b"{}"), ("HelixSR/helper.exe", PE)])
        other = self.mk("Need_For_Speed_Win_ISO_EN.zip", [("nfs/disc.iso", b"ISO")])
        g = main.zip_inspect(game, "The Simpsons: Hit & Run")
        self.assertTrue(g["ok"] and g["match"])
        self.assertFalse(main.zip_inspect(plugin, "The Simpsons: Hit & Run")["ok"])
        self.assertEqual(main.zip_inspect(plugin)["reason"], "архів плагіна Decky")
        self.assertFalse(main.zip_inspect(build, "X")["ok"])
        self.assertFalse(main.zip_inspect(code, "The Simpsons: Hit & Run")["ok"])
        o = main.zip_inspect(other, "The Simpsons: Hit & Run")
        self.assertTrue(o["ok"])
        self.assertFalse(o["match"])
        self.assertFalse(main.zip_inspect(put(self.dir/"bad.zip", b"nope"))["ok"])

    def test_install_rejects_foreign_zip(self):
        self.mk("OldGames-0.8.0.zip", [("OldGames/plugin.json", b"{}"), ("OldGames/main.py", b""), ("x.exe", PE)])
        root = self.dir/"Games/OldGames"
        root.mkdir(parents=True)
        p = main.Plugin()
        p.db = dict(default="", games={}, favorites={})
        p.job = p.task = None
        p.items = {"g": dict(key="g", title="G")}
        with mock.patch.object(main, "local", lambda: {x.name: x for x in self.dir.glob("*.zip")}),                 mock.patch.object(main, "drives", lambda: {"internal": root}), mock.patch.object(main, "ROOT", root), mock.patch.object(main, "DB", root/"library.json"):
            async def run():
                await p.install("g", "", "OldGames-0.8.0.zip", "", "internal")
                while p.job:
                    await asyncio.sleep(.02)
            asyncio.run(run())
            self.assertIn("не схожий", p.task.error)
            self.assertNotIn("g", p.db["games"])
            self.assertFalse((root/"g").exists())
            self.assertEqual([x for x in (root/".tmp").iterdir()], [], "тимчасова тека прибрана")
            listed = asyncio.run(p.local_archives("g"))
        self.assertEqual((listed["items"], listed["hidden"]), ([], 1))
        self.assertIsNone(p.job)


class MiscTest(unittest.TestCase):
    def test_parse_size(self):
        self.assertEqual(main.parse_size("1019,07 МБ"), int(1019.07*1024**2))
        self.assertEqual(main.parse_size("2,3 ГБ"), int(2.3*1024**3))
        self.assertEqual(main.parse_size(""), 0)

    def test_archive_hint(self):
        self.assertEqual(main.archive_hint("The_Simpsons_Hit_and_Run_Win_Preinstalled_EN.zip"), "preinstalled")
        self.assertEqual(main.archive_hint("TMNT_Win_ISO_EN.zip"), "iso")
        self.assertEqual(main.archive_hint("Game_Setup.zip"), "installer")
        self.assertEqual(main.archive_hint("Isometric_Win_EN.zip"), "")


if __name__ == "__main__":
    unittest.main()
