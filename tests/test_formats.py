import io
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import main  # noqa: E402

PE = b"MZ\x90\x00" + b"\x00"*64


def li(cls, href, name, size="1.0 GB"):
    return (f'<li class="game-file {cls}"><a class="game-file-link" href="{href}"><svg class="game-file-icon"><path d="M0"/></svg>'
            f'<span class="game-file-name">{name}</span></a><span class="game-file-meta"><span class="game-badge">EN</span></span>'
            f'<span class="game-file-size">{size}</span></li>')


def uid(n):
    return f"00000000-0000-0000-0000-{n:012d}"


def fl(n, name, size="1.0 GB"):
    return li("game-file-file", f"https://oldgamesdownload.com/file/{uid(n)}/", name, size)


PAGE = (
    '<div class="game-screenshots"><section class="game-screenshots-group" data-platform="windows"><h3>Windows</h3></section></div>'
    '<div class="game-downloads">'
    '<section class="game-platform" data-platform="dos"><div class="game-platform-body"><ul class="game-filelist">'
    + fl(90, "Game_DOS_EN.zip") +
    '</ul></div></section>'
    '<section class="game-platform" data-platform="windows"><div class="game-platform-body"><div class="game-filegroup game-filegroup-main"><ul class="game-filelist">'
    + fl(1, "Game_Win_Preinstalled_EN.zip", "1.51 GB") + '<li class="game-file-extras"><details class="game-file-instructions"><summary>x</summary></details></li>'
    + fl(2, "Game_Win_RIP.rar") + fl(3, "Game_Win_Setup.7z") + fl(4, "Game_Win_ISO.iso") + fl(5, "setup_game_1.0.exe")
    + fl(6, "Big_Win.part1.rar") + fl(7, "Big_Win.part2.rar") + fl(8, "Big_Win.part3.rar")
    + fl(9, "Split_Win.7z.001") + fl(10, "Split_Win.7z.002")
    + fl(11, "Broken.part1.rar") + fl(12, "Broken.part3.rar")
    + fl(13, "Game_Win.bin")
    + '</ul></div><div class="game-filegroup game-filegroup-documents"><ul class="game-filelist">'
    + li("game-file-manual", "https://oldgamesdownload.com/manual/game-windows-manual-english/", "Game - Windows Manual - English")
    + li("game-file-readme", "https://oldgamesdownload.com/manual/game-windows-readme-english/", "Game - Windows Readme - English")
    + '</ul></div></div></section>'
    '<section class="game-platform" data-platform="mac"><div class="game-platform-body"><ul class="game-filelist">' + fl(91, "Game_Mac.dmg") + '</ul></div></section>'
    '<details class="game-platform game-platform-other" open><summary>Other resources</summary><div class="game-platform-body"><ul class="game-filelist">'
    + li("game-file-manual", "https://oldgamesdownload.com/manual/game-playstation-2-manual-english/", "Game - PlayStation 2 Manual - English")
    + li("game-file-manual", "https://oldgamesdownload.com/manual/game-pc-manual-english/", "Game - PC Manual - English")
    + '</ul></div></details></div>')


class PageTest(unittest.TestCase):
    def test_only_windows(self):
        d = main.parse_page_files(PAGE)
        names = [w["display"] for w in d["win"]]
        self.assertIn("Game_Win_Preinstalled_EN.zip", names)
        for x in ("Game_Win_RIP.rar", "Game_Win_Setup.7z", "Game_Win_ISO.iso", "setup_game_1.0.exe"):
            self.assertIn(x, names)
        self.assertIn("Big_Win.part1.rar (3 частин)", names)
        self.assertIn("Split_Win.7z.001 (2 частин)", names)
        big = next(w for w in d["win"] if w["name"] == "Big_Win.part1.rar")
        self.assertEqual([p["uid"] for p in big["parts"]], [uid(6), uid(7), uid(8)])
        allids = {w["uid"] for w in d["win"]} | {o[0] for o in d["other"]}
        self.assertNotIn(uid(90), allids, "DOS")
        self.assertNotIn(uid(91), allids, "Mac")
        self.assertIn([uid(13), "Game_Win.bin"], d["other"])
        self.assertIn(uid(11), {o[0] for o in d["other"]}, "неповний набір частин — лише браузер")
        docs = [n for _, n in d["docs"]]
        self.assertEqual(docs, ["Game - Windows Manual - English", "Game - Windows Readme - English", "Game - PC Manual - English"])
        self.assertEqual(main.files(PAGE)[0], [uid(1), "Game_Win_Preinstalled_EN.zip"])
        self.assertEqual(next(w for w in d["win"] if w["uid"] == uid(1))["size"], "1.51 GB")

    def test_no_windows_section(self):
        dos = PAGE.replace('data-platform="windows"><div class="game-platform-body">', 'data-platform="dos"><div class="game-platform-body">')
        d = main.parse_page_files(dos)
        self.assertEqual((d["win"], d["other"]), ([], []))

    def test_volume_parts(self):
        self.assertEqual(main.volume_part("X.part02.rar"), ("x.rar", 2))
        self.assertEqual(main.volume_part("X.7z.003"), ("x.7z", 3))
        self.assertEqual(main.volume_part("X.r00"), ("x.rar", 2))
        self.assertIsNone(main.volume_part("X.rar"))
        win, broken = main.group_volumes([dict(uid="a", name="Old.rar"), dict(uid="b", name="Old.r00"), dict(uid="c", name="Old.r01")])
        self.assertEqual([p["uid"] for p in win[0]["parts"]], ["a", "b", "c"])


SLT_OK = """
Path = game.7z
Type = 7z
Physical Size = 1234

----------
Path = Game
Folder = +
Size = 0
Attributes = D_ drwxr-xr-x

Path = Game/game.exe
Folder = -
Size = 1000
Attributes = A_ -rw-r--r--

Path = Game/data.bin
Folder = -
Size = 2000
Attributes = A_ -rw-r--r--
"""


class ListingTest(unittest.TestCase):
    def test_7z_listing(self):
        e = main.parse_7z_slt(SLT_OK)
        self.assertEqual([x["path"] for x in e], ["Game", "Game/game.exe", "Game/data.bin"])
        self.assertEqual(main.check_listing(e, 10*main.GIB), 3000)
        for bad in ("../evil.exe", "Game/../../evil.exe", "/etc/passwd", "C:\\Windows\\x.dll", "..\\evil.exe", "prefix/pfx/x"):
            text = SLT_OK + f"\nPath = {bad}\nFolder = -\nSize = 1\nAttributes = A_ -rw-r--r--\n"
            with self.assertRaises(ValueError, msg=bad):
                main.check_listing(main.parse_7z_slt(text), 10*main.GIB)
        link = SLT_OK + "\nPath = Game/link\nFolder = -\nSize = 11\nAttributes = A_ -lrwxrwxrwx\nSymbolic Link = /etc/passwd\n"
        with self.assertRaisesRegex(ValueError, "посилання"):
            main.check_listing(main.parse_7z_slt(link), 10*main.GIB)
        with self.assertRaises(ValueError):
            main.check_listing(main.parse_7z_slt(SLT_OK), main.GIB+1000)
        with self.assertRaises(ValueError):
            main.check_listing([], 10*main.GIB)

    def test_bsdtar_listing(self):
        ok = ("drwxr-xr-x  0 0      0           0 Jan  1  2020 Game/\n"
              "-rw-r--r--  0 0      0        1000 Jan  1 12:00 Game/My Game.exe\n")
        e = main.parse_bsdtar_tv(ok)
        self.assertEqual(e[1]["path"], "Game/My Game.exe")
        self.assertEqual(main.check_listing(e, 10*main.GIB), 1000)
        with self.assertRaises(ValueError):
            main.check_listing(main.parse_bsdtar_tv(ok+"-rw-r--r--  0 0 0 5 Jan  1  2020 ../evil\n"), 10*main.GIB)
        with self.assertRaisesRegex(ValueError, "посилання"):
            main.check_listing(main.parse_bsdtar_tv(ok+"lrwxrwxrwx  0 0 0 0 Jan  1  2020 Game/l -> /etc/passwd\n"), 10*main.GIB)
        with self.assertRaises(ValueError):
            main.parse_bsdtar_tv("garbage line\n")


class HeadTest(unittest.TestCase):
    def test_magic(self):
        main.check_head(b"Rar!\x1a\x07\x01\x00", "x.rar")
        main.check_head(b"7z\xbc\xaf\x27\x1c\x00", "x.7z.001")
        main.check_head(b"anything", "x.7z.002")
        main.check_head(b"MZ\x90", "setup.exe")
        for data, name in ((b"<!DOCTYPE html>", "x.rar"), (b"<html>", "x.iso"), (b"PK\x03\x04", "x.rar"), (b"Rar!", "x.zip")):
            with self.assertRaises(ValueError, msg=name):
                main.check_head(data, name)
        with tempfile.TemporaryDirectory() as tmp:
            iso = Path(tmp)/"x.iso"
            iso.write_bytes(b"\0"*0x8001+b"CD001"+b"\0"*100)
            main.verify_download(iso, "x.iso")
            iso.write_bytes(b"\0"*0x9000)
            with self.assertRaises(ValueError):
                main.verify_download(iso, "x.iso")


class UnpackAnyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_single_exe_is_installer(self):
        src = self.dir/"dl.bin"
        src.write_bytes(PE+b"Inno Setup Setup Data (5.5.0)")
        dest = self.dir/"game"
        dest.mkdir()
        task = main.Task("k", "K", main.ORDER)
        task.begin("unpack")
        main.unpack_any(src, dest, task, "setup_game_1.0.exe")
        info = main.classify(dest, "setup_game_1.0.exe")
        self.assertEqual((info["kind"], info["tech"], info["installer"]), ("installer", "inno", "setup_game_1.0.exe"))
        self.assertNotIn("disc", task.stages)

    def tool_or_skip(self):
        if not (shutil.which("7z") or shutil.which("bsdtar")):
            self.skipTest("немає 7z/bsdtar (перевіряється на консолі)")

    def test_tool_extract_real(self):
        self.tool_or_skip()
        arc = self.dir/"good.7z"   # ZIP-вміст з іменем .7z: 7z/bsdtar визначають формат за вмістом
        with zipfile.ZipFile(arc, "w") as z:
            z.writestr("Game/game.exe", PE)
            z.writestr("Game/data/a.txt", b"a")
        dest = self.dir/"out"
        dest.mkdir()
        task = main.Task("k", "K", main.ORDER)
        task.begin("unpack")
        main.unpack_any(arc, dest, task, "good.7z")
        self.assertEqual((dest/"Game/game.exe").read_bytes(), PE)

    def test_tool_extract_rejects_dotdot(self):
        self.tool_or_skip()
        arc = self.dir/"evil.rar"
        with zipfile.ZipFile(arc, "w") as z:
            z.writestr("ok.exe", PE)
            z.writestr("../evil.exe", PE)
        dest = self.dir/"out"
        dest.mkdir()
        task = main.Task("k", "K", main.ORDER)
        task.begin("unpack")
        with self.assertRaises(ValueError):
            main.unpack_any(arc, dest, task, "evil.rar")
        self.assertFalse((self.dir/"evil.exe").exists())
        self.assertEqual(list(dest.iterdir()), [], "нічого не розпаковано до перевірки списку")


if __name__ == "__main__":
    unittest.main()
