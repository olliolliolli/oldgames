import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
import sys as _sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import main  # noqa: E402

PE = b"MZ\x90\x00" + b"\x00"*64


def put(path, data=b""):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def vdf(entries):
    out = b"\x00shortcuts\x00"
    for i, (appid, exe) in enumerate(entries):
        out += b"\x00"+str(i).encode()+b"\x00"
        out += b"\x02appid\x00"+int(appid).to_bytes(4, "little")
        out += b"\x01exe\x00"+('"'+exe+'"').encode()+b"\x00"
        out += b"\x02LastPlayTime\x00"+(0).to_bytes(4, "little")
        out += b"\x00tags\x00\x01" + b"0\x00OldGames\x00" + b"\x08"
        out += b"\x08"
    return out+b"\x08\x08"


def can_symlink(base):
    try:
        (base/"_t").mkdir()
        os.symlink(base/"_t", base/"_l", target_is_directory=True)
        os.unlink(base/"_l")
        return True
    except (OSError, NotImplementedError):
        return False


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.home = self.dir/"home"
        self.root = self.home/"Games/OldGames"
        self.root.mkdir(parents=True)
        self.steam = self.home/".local/share/Steam"
        self.patches = [mock.patch.object(main, "HOME", self.home), mock.patch.object(main, "ROOT", self.root), mock.patch.object(main, "DB", self.root/"library.json"), mock.patch.object(main, "RUNNER", self.root/"oldgames-run.py"),
                        mock.patch.object(main, "STEAM", self.steam), mock.patch.object(main, "drives", lambda: {"internal": self.root})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def plugin(self, games):
        p = main.Plugin()
        p.db = dict(default="", games=games, favorites={})
        p.artcache = {}
        return p

    def game(self, k="g"):
        g = self.root/k
        put(g/"G/game.exe", PE)
        main.write_marker(g, k)
        return g


class SteamOwnershipTest(Base):
    def test_vdf_and_owner(self):
        put(self.steam/"userdata/7/config/shortcuts.vdf", vdf([(3037841490, str(self.root/"play-g")), (42, "/usr/bin/steam-other")]))
        self.assertEqual(main.shortcut_owner(3037841490, "g"), self.steam/"userdata/7")
        self.assertIsNone(main.shortcut_owner(42, "g"), "чужий ярлик")
        self.assertIsNone(main.shortcut_owner(3037841490, "h"), "ярлик іншої гри OldGames")
        self.assertIsNone(main.shortcut_owner(None, "g"))
        put(self.steam/"userdata/8/config/shortcuts.vdf", b"\x00shortcuts\x00\x05bad")
        self.assertEqual(main.shortcut_owner(3037841490, "g"), self.steam/"userdata/7")

    def test_unconfirmed_appid_keeps_steam(self):
        self.game()
        grid = self.steam/"userdata/7/config/grid"
        put(grid/"42p.png", b"x")
        put(self.steam/"steamapps/shadercache/42/a.bin", b"c")
        put(self.steam/"steamapps/compatdata/42/pfx/user.reg", b"saves of another game")
        put(self.steam/"userdata/7/config/shortcuts.vdf", vdf([(42, "/home/deck/OtherLauncher/run.sh")]))
        plan = main.removal_plan(dict(key="g", appid=42, disk="internal"), "g")
        self.assertEqual([i["label"] for i in plan if "Steam" in i["label"] or "шейдер" in i["label"]], [])
        p = self.plugin({"g": dict(key="g", appid=42, disk="internal", title="G")})
        r = asyncio.run(p.uninstall("g"))
        self.assertFalse(r["steam_owned"])
        self.assertTrue((grid/"42p.png").exists())
        self.assertTrue((self.steam/"steamapps/shadercache/42/a.bin").exists())
        self.assertTrue((self.steam/"steamapps/compatdata/42/pfx/user.reg").exists())
        self.assertFalse((self.root/"g").exists())


class OwnershipTest(Base):
    def test_marker_required(self):
        g = self.root/"g"
        put(g/"x.exe", PE)
        with self.assertRaisesRegex(ValueError, "маркера"):
            main.game_dir(dict(disk="internal"), "g")
        main.write_marker(g, "other")
        with self.assertRaises(ValueError):
            main.game_dir(dict(disk="internal"), "g")
        p = self.plugin({"g": dict(key="g", disk="internal", title="G")})
        with self.assertRaises(ValueError):
            asyncio.run(p.uninstall("g"))
        self.assertTrue((g/"x.exe").exists(), "тека без маркера не видаляється")
        main.write_marker(g, "g")
        self.assertEqual(main.game_dir(dict(disk="internal"), "g"), g)

    def test_symlinked_root_rejected(self):
        if not can_symlink(self.dir):
            self.skipTest("симлінки недоступні")
        real = self.dir/"elsewhere"
        put(real/"g/x.exe", PE)
        main.write_marker(real/"g", "g")
        link_root = self.home/"Games/Link"
        os.symlink(real, link_root, target_is_directory=True)
        with mock.patch.object(main, "drives", lambda: {"internal": link_root}):
            with self.assertRaisesRegex(ValueError, "символьне"):
                main.drive("internal")
            with self.assertRaises(ValueError):
                main.game_dir(dict(disk="internal"), "g")
        os.symlink(real/"g", self.root/"h", target_is_directory=True)
        with self.assertRaises(ValueError):
            main.game_dir(dict(disk="internal"), "h")

    def test_clean_tmp_only_own(self):
        own_old = self.root/".tmp/og-old"
        own_new = self.root/".tmp/og-new"
        foreign = self.root/".tmp/user-backup"
        loose = self.root/"tmp-my-files"
        for d in (own_old, own_new, foreign, loose):
            put(d/"data.bin", b"1")
        put(own_old/main.TMP_MARKER, b"{}")
        put(own_new/main.TMP_MARKER, b"{}")
        old = time.time()-7200
        os.utime(own_old/main.TMP_MARKER, (old, old))
        self.assertEqual(main.clean_tmp(self.root), 1)
        self.assertFalse(own_old.exists())
        self.assertTrue(own_new.exists() and foreign.exists() and loose.exists())


class SavesTest(Base):
    def test_backup_verified_and_no_saves_needs_force(self):
        g = self.game()
        p = self.plugin({"g": dict(key="g", disk="internal", title="G")})
        with self.assertRaisesRegex(ValueError, "NO_SAVES"):
            asyncio.run(p.uninstall("g", True))
        self.assertTrue(g.exists(), "без копії збережень — не видаляємо")
        put(g/"prefix/pfx/drive_c/users/steamuser/Saved Games/G/slot1.sav", b"progress")
        path, n = main.backup_saves(g, "g")
        self.assertEqual(n, 1)
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
        path2, _ = main.backup_saves(g, "g")
        self.assertNotEqual(path, path2, "копія не перезаписує попередню")
        self.assertFalse(list((self.root/"saves").glob(".g-*")), "тимчасових файлів не лишилось")
        r = asyncio.run(p.uninstall("g", True))
        self.assertTrue(Path(r["saves"]).is_file())
        self.assertFalse(g.exists())

    def test_force_without_saves(self):
        g = self.game()
        p = self.plugin({"g": dict(key="g", disk="internal", title="G")})
        r = asyncio.run(p.uninstall("g", True, True))
        self.assertEqual(r["saves"], "")
        self.assertFalse(g.exists())


class LockTest(Base):
    def test_one_operation_per_game(self):
        self.game()
        p = self.plugin({"g": dict(key="g", disk="internal", title="G")})
        p.locks.add("g")
        for coro in (p.uninstall("g"), p.apply_fix("g", "x"), p.revert_fix("g", "x")):
            with self.assertRaisesRegex(ValueError, "іншa|інша"):
                asyncio.run(coro)
        self.assertTrue((self.root/"g").exists())


class InstallerConfirmTest(Base):
    def test_local_installer_needs_sha(self):
        self.game()
        row = dict(key="g", disk="internal", title="G", state="needs_install", installer="G/game.exe", tech="inno", source="local", sha256_list=["ab"*32])
        p = self.plugin({"g": row})
        with self.assertRaisesRegex(ValueError, "Підтвердіть"):
            asyncio.run(p.install_game("g", "auto"))
        with self.assertRaisesRegex(ValueError, "Підтвердіть"):
            asyncio.run(p.install_game("g", "auto", "cd"*32))
        self.assertIsNone(p.job)

    def test_local_archive_does_not_autorun(self):
        g = self.game()
        put(g/"Disc/SETUP.EXE", PE+b"Inno Setup Setup Data (5.5.0)")
        (g/"G/game.exe").unlink()
        p = self.plugin({})
        task = main.Task("g", "G", main.ORDER)
        row = dict(key="g", title="G", disk="internal", source="local")
        with mock.patch.object(main.Plugin, "_install", side_effect=AssertionError("інсталятор не має запускатися")):
            out = p._setup(task, row, g)
        self.assertEqual(out["state"], "needs_install")
        self.assertIn("підтвердження", task.warning)


class KeyTest(Base):
    def test_prepare_uses_task_key(self):
        put(self.home/"Downloads/G_Win_Preinstalled_EN.zip", b"")
        with zipfile.ZipFile(self.home/"Downloads/G_Win_Preinstalled_EN.zip", "w") as z:
            z.writestr("G_Win_Preinstalled_EN/Game/g.exe", PE)
        p = self.plugin({})
        task = main.Task("good", "G", main.ORDER[1:])
        row = dict(key="../../evil", title="G", disk="internal")
        with mock.patch.object(main, "local", lambda: {x.name: x for x in (self.home/"Downloads").glob("*.zip")}), \
                mock.patch.object(main, "load_fixdb", lambda: dict(library={}, games=[])):
            out = p.prepare(task, row, "", "G_Win_Preinstalled_EN.zip", "")
        self.assertEqual(out["key"], "good")
        self.assertTrue((self.root/"good").is_dir())
        self.assertTrue(main.owned(self.root/"good", "good"))
        self.assertFalse((self.dir/"evil").exists())
        self.assertEqual(len(out["sha256_list"][0]), 64)
        self.assertEqual(out["source"], "local")


class EnvAndUpdateTest(unittest.TestCase):
    def test_env_allowlist(self):
        self.assertEqual(main.parse_env("DXVK_HUD=fps PROTON_USE_WINED3D=1 WINEDLLOVERRIDES=d3d8=n,b"), {"DXVK_HUD": "fps", "PROTON_USE_WINED3D": "1", "WINEDLLOVERRIDES": "d3d8=n,b"})
        for bad in ("FOO=1", "WINEDLLPATH=/tmp", "WINELOADER=/x", "WINESERVER=/x", "GIO_EXTRA_MODULES=/x", "PYTHONSTARTUP=/x"):
            with self.assertRaises(ValueError, msg=bad):
                main.parse_env(bad)

    def test_update_requires_sha_and_repo(self):
        import copy
        fx = json.loads((Path(__file__).parent/"fixtures/github_release.json").read_text("utf8"))
        data = copy.deepcopy(fx)
        data["assets"] = data["assets"][:1]
        data["assets"][0]["digest"] = None
        r = main.check_release("0.9.2", lambda url, limit=0: json.dumps(data).encode())
        self.assertFalse(r["newer"])
        self.assertIn("SHA-256", r["blocked"])
        other = copy.deepcopy(fx)
        other["assets"][0]["browser_download_url"] = "https://github.com/someone/else/releases/download/v9/OldGames.zip"
        with self.assertRaises(ValueError):
            main.parse_release(other)
        insecure = copy.deepcopy(fx)
        insecure["assets"][0]["browser_download_url"] = "http://github.com/olliolliolli/oldgames/releases/download/v0.9.3/OldGames.zip"
        with self.assertRaises(ValueError):
            main.parse_release(insecure)


class DbTest(Base):
    def test_atomic_save_and_backup(self):
        p = self.plugin({"g": dict(key="g")})
        p.save()
        p.db["games"]["h"] = dict(key="h")
        p.save()
        self.assertEqual(json.loads((self.root/"library.json.bak").read_text())["games"].keys(), {"g"})
        (self.root/"library.json").write_text("{broken")
        self.assertEqual(set(main.load_db()["games"]), {"g"}, "відновлення з резервної копії")
        self.assertFalse(list(self.root.glob(".library-*")))


class ToolLimitsTest(unittest.TestCase):
    """HIGH-04: потоковий вивід з лімітом, загальний тайм-аут, сторож без прогресу."""

    def test_output_limit(self):
        with self.assertRaisesRegex(ValueError, "Завеликий"):
            main.run_capped([sys.executable, "-c", "import sys;sys.stdout.write('x'*300000)"], timeout=30, limit=1000)
        code, out = main.run_capped([sys.executable, "-c", "print('ok')"], timeout=30)
        self.assertEqual((code, out.strip()), (0, b"ok"))

    def test_timeout_kills(self):
        t0 = time.monotonic()
        with self.assertRaisesRegex(ValueError, "час"):
            main.run_capped([sys.executable, "-c", "import time;time.sleep(30)"], timeout=1)
        self.assertLess(time.monotonic()-t0, 15)

    def test_idle_watchdog(self):
        import subprocess
        proc = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(30)"], start_new_session=True)
        dog = main.Watchdog(proc, 60, None, 1, lambda: 0)
        dog.start()
        proc.wait(timeout=15)
        dog.join(5)
        self.assertEqual(dog.reason, "архіватор не робить прогресу")


class InstallerGateTest(Base):
    """HIGH-05: жоден шлях не запускає локальний інсталятор без підтвердження SHA-256."""

    def row(self, g):
        setup = put(g/"Disc/SETUP.EXE", PE+b"Inno Setup Setup Data (5.5.0)")
        return dict(key="g", disk="internal", title="G", state="needs_install", installer="Disc/SETUP.EXE", tech="inno",
                    source="local", sha256_list=["ab"*32], installer_sha256=main.sha256_file(setup)), setup

    def test_gate(self):
        g = self.game()
        row, setup = self.row(g)
        with self.assertRaisesRegex(ValueError, "не підтверджено"):
            main.installer_gate(g, row)
        row["installer_confirmed"] = "ab"*32
        self.assertEqual(main.installer_gate(g, row), setup)
        setup.write_bytes(PE+b"tampered")
        with self.assertRaisesRegex(ValueError, "змінився"):
            main.installer_gate(g, row)
        site = dict(row, source="site")
        site.pop("installer_confirmed")
        self.assertEqual(main.installer_gate(g, site), setup, "каталог — тихе встановлення лишається (рішення користувача)")

    def test_runner_refuses_unconfirmed(self):
        g = self.game()
        row, _ = self.row(g)
        (self.root/"library.json").write_text(json.dumps(dict(default="P", games={"g": row})))
        with mock.patch.object(main, "tools", lambda: {"P": Path("/nonexistent/proton")}), \
                mock.patch.object(main.subprocess, "call", side_effect=AssertionError("інсталятор не можна запускати")), \
                mock.patch.object(main.os, "execv", side_effect=AssertionError("не можна")):
            self.assertEqual(main.run_main(["run", "g"]), 1)

    def test_launch_resets_confirmation(self):
        g = self.game()
        row, _ = self.row(g)
        row["installer_confirmed"] = "ab"*32
        put(g/"Other/setup.exe", PE+b"Nullsoft Install System")
        p = self.plugin({"g": row})
        with mock.patch.object(main, "tools", lambda: {"P": Path("/x/proton")}):
            asyncio.run(p.launch("g", "Other/setup.exe"))
        self.assertNotIn("installer_confirmed", row)
        with self.assertRaises(ValueError):
            main.installer_gate(g, row)


@unittest.skipIf(os.name != "posix", "flock — лише Linux")
class GameLockTest(Base):
    """HIGH-06: міжпроцесне блокування між запуском (oldgames-run.py) і видаленням/фіксами."""

    def test_running_game_blocks_removal(self):
        g = self.game()
        held = main.GameLock(g, exclusive=False).acquire()      # як oldgames-run.py під час гри
        try:
            with self.assertRaisesRegex(ValueError, "запущена"):
                main.GameLock(g).acquire()
            p = self.plugin({"g": dict(key="g", disk="internal", title="G")})
            with self.assertRaisesRegex(ValueError, "запущена"):
                asyncio.run(p.uninstall("g"))
            self.assertTrue(g.exists())
            with self.assertRaises(ValueError):
                asyncio.run(p.revert_fix("g", "x"))
            main.GameLock(g, exclusive=False).acquire().release()   # другий запуск не заважає
        finally:
            held.release()
        with main.GameLock(g):
            pass

    def test_removal_blocks_launch(self):
        g = self.game()
        with main.GameLock(g):
            with self.assertRaises(ValueError):
                main.GameLock(g, exclusive=False).acquire()
            p = self.plugin({"g": dict(key="g", disk="internal", title="G", exe="G/game.exe", state="ready")})
            with mock.patch.object(main, "tools", lambda: {"P": Path("/x/proton")}):
                with self.assertRaises(ValueError):
                    asyncio.run(p.launch("g", ""))

    def test_lock_file_symlink_refused(self):
        g = self.game()
        os.symlink(self.dir/"victim", g/main.LOCK_NAME)
        with self.assertRaises((ValueError, OSError)):
            main.GameLock(g).acquire()
        self.assertFalse((self.dir/"victim").exists())


if __name__ == "__main__":
    unittest.main()
