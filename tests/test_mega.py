import base64
import io
import os
import shutil
import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import main  # noqa: E402


def backend():
    try:
        return main.aes_backend()
    except ValueError:
        return None


AES = backend()


def make_file(aes, size, seed=7):
    """Синтетичний файл MEGA: (посилання, шифротекст, відкритий текст)."""
    rnd = __import__("random").Random(seed)
    plain = bytes(rnd.getrandbits(8) for _ in range(size))
    key = bytes(rnd.getrandbits(8) for _ in range(16))
    nonce = bytes(rnd.getrandbits(8) for _ in range(8))
    cipher = aes.ctr(key, nonce+b"\0"*8, plain)
    macs = [main.mega_chunk_mac(aes, key, nonce, plain[s:s+n]) for s, n in main.mega_chunks(size)]
    meta = main.mega_file_mac(aes, key, macs)
    k = struct.unpack(">4I", key)
    w4, w5 = struct.unpack(">2I", nonce)
    w6, w7 = meta
    words = (k[0] ^ w4, k[1] ^ w5, k[2] ^ w6, k[3] ^ w7, w4, w5, w6, w7)
    link = "https://mega.nz/file/AbCdEf12#"+base64.urlsafe_b64encode(struct.pack(">8I", *words)).decode().rstrip("=")
    return link, cipher, plain


class Resp(io.BytesIO):
    status = 206

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpener:
    """Віддає шифротекст з Range; cut — обірвати після N байт (None — до кінця)."""

    def __init__(self, cipher, cut=None):
        self.cipher, self.cut, self.ranges = cipher, cut, []

    def open(self, req, timeout=0):
        start = int(req.headers.get("Range", "bytes=0-").split("=")[1].split("-")[0])
        self.ranges.append(start)
        data = self.cipher[start:]
        if self.cut is not None:
            data = data[:self.cut]
            self.cut = None
        r = Resp(data)
        r.headers = {"Content-Range": f"bytes {start}-{len(self.cipher)-1}/{len(self.cipher)}"} if start else {}
        return r


@unittest.skipIf(AES is None, "немає libcrypto/openssl")
class MegaCryptoTest(unittest.TestCase):
    def test_chunks(self):
        ch = main.mega_chunks(10*1048576)
        self.assertEqual([n for _, n in ch[:9]], [131072*i for i in range(1, 9)]+[1048576])
        self.assertEqual(sum(n for _, n in ch), 10*1048576)
        self.assertEqual(ch[1][0], 131072)

    def test_ctr_resume_equals_full(self):
        key, nonce = os.urandom(16), os.urandom(8)
        plain = os.urandom(700000)
        cipher = AES.ctr(key, nonce+b"\0"*8, plain)
        for off in (16, 131072, 393216, 699984):
            part = AES.ctr(key, main.mega_ctr_iv(nonce, off), cipher[off:])
            self.assertEqual(part, plain[off:], off)
        with self.assertRaises(ValueError):
            main.mega_ctr_iv(nonce, 15)

    def test_cli_matches_lib(self):
        if not shutil.which("openssl") or not isinstance(AES, main.AesLib):
            self.skipTest("потрібні обидва бекенди")
        cli = main.AesCli()
        key, iv, data = os.urandom(16), os.urandom(16), os.urandom(4096)
        self.assertEqual(cli.ctr(key, iv, data), AES.ctr(key, iv, data))
        self.assertEqual(cli.cbc(key, iv, data), AES.cbc(key, iv, data))

    def test_link(self):
        with self.assertRaises(main.MegaError):
            main.mega_link("https://mega.nz/folder/abc#def")
        with self.assertRaises(main.MegaError):
            main.mega_link("https://mega.nz/file/abc#short")


@unittest.skipIf(AES is None, "немає libcrypto/openssl")
class MegaFetchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.root = self.dir/"sd/Games/OldGames"
        self.root.mkdir(parents=True)
        self.size = 1500000
        self.link, self.cipher, self.plain = make_file(AES, self.size)
        self.api = lambda cmd: {"s": self.size, "g": "https://gfs270n1.userstorage.mega.co.nz/dl/xyz"}
        self.task = main.Task("riddick", "R", main.ORDER)
        self.task.begin("download")

    def tearDown(self):
        self.tmp.cleanup()

    def test_resume_after_drop_keeps_partial(self):
        dst = self.dir/"out.zip"
        op = FakeOpener(self.cipher, cut=600000)
        with self.assertRaises(ConnectionError):
            main.mega_fetch(self.link, dst, self.task, "riddick", self.root, api=self.api, opener=op, aes=AES)
        part = self.root/".partial/riddick-AbCdEf12.part"
        self.assertTrue(part.is_file(), "частковий файл не видаляється при збої")
        man = main.json.loads((self.root/".partial/riddick-AbCdEf12.json").read_text())
        self.assertGreater(man["offset"], 0)
        self.assertIn(man["offset"], [s for s, _ in main.mega_chunks(self.size)])
        main.mega_fetch(self.link, dst, self.task, "riddick", self.root, api=self.api, opener=op, aes=AES)
        self.assertEqual(op.ranges[1], man["offset"], "продовження з місця зупинки (Range)")
        self.assertEqual(dst.read_bytes(), self.plain)
        self.assertFalse(part.exists())

    def test_tampered_partial_is_redownloaded(self):
        """HIGH-03: вміст відновленої частини перевіряється заново, зіпсований хвіст качається повторно."""
        dst = self.dir/"out.zip"
        op = FakeOpener(self.cipher, cut=900000)
        with self.assertRaises(ConnectionError):
            main.mega_fetch(self.link, dst, self.task, "riddick", self.root, api=self.api, opener=op, aes=AES)
        part = self.root/".partial/riddick-AbCdEf12.part"
        data = bytearray(part.read_bytes())
        data[300000] ^= 0xFF          # підміна всередині другого чанку (131072..393216)
        part.write_bytes(bytes(data))
        main.mega_fetch(self.link, dst, self.task, "riddick", self.root, api=self.api, opener=op, aes=AES)
        self.assertEqual(op.ranges[1], 131072, "продовжено з першого зіпсованого чанку")
        self.assertEqual(dst.read_bytes(), self.plain)

    def test_wrong_content_range(self):
        op = FakeOpener(self.cipher, cut=600000)
        with self.assertRaises(ConnectionError):
            main.mega_fetch(self.link, self.dir/"o", self.task, "riddick", self.root, api=self.api, opener=op, aes=AES)

        class Bad(FakeOpener):
            def open(self, req, timeout=0):
                r = super().open(req, timeout)
                r.headers = {"Content-Range": "bytes 0-1/2"}
                return r
        with self.assertRaisesRegex(main.MegaError, "продовження"):
            main.mega_fetch(self.link, self.dir/"o", self.task, "riddick", self.root, api=self.api, opener=Bad(self.cipher), aes=AES)
        self.assertTrue((self.root/".partial/riddick-AbCdEf12.part").exists())

    def test_http_url_rejected(self):
        api = lambda cmd: {"s": self.size, "g": "http://gfs270n1.userstorage.mega.co.nz/dl/xyz"}
        with self.assertRaisesRegex(main.MegaError, "незахищен"):
            main.mega_fetch(self.link, self.dir/"o", self.task, "riddick", self.root, api=api, opener=FakeOpener(self.cipher), aes=AES)

    def test_partial_symlink_refused(self):
        victim = self.dir/"victim.bin"
        victim.write_bytes(b"keep")
        (self.root/".partial").mkdir(exist_ok=True)
        try:
            os.symlink(victim, self.root/".partial/riddick-AbCdEf12.part")
        except (OSError, NotImplementedError):
            self.skipTest("симлінки недоступні")
        with self.assertRaises((ValueError, OSError)):
            main.mega_fetch(self.link, self.dir/"o", self.task, "riddick", self.root, api=self.api, opener=FakeOpener(self.cipher), aes=AES)
        self.assertEqual(victim.read_bytes(), b"keep")

    def test_mac_mismatch(self):
        bad = bytearray(self.cipher)
        bad[200000] ^= 1
        with self.assertRaisesRegex(main.MegaError, "MAC"):
            main.mega_fetch(self.link, self.dir/"o", self.task, "riddick", self.root, api=self.api, opener=FakeOpener(bytes(bad)), aes=AES)
        self.assertFalse((self.root/".partial/riddick-AbCdEf12.part").exists())

    def test_quota_from_api_and_empty_stream(self):
        def api(cmd):
            raise main.MegaQuota("-17")
        with self.assertRaises(main.MegaQuota):
            main.mega_fetch(self.link, self.dir/"o", self.task, "riddick", self.root, api=api, opener=FakeOpener(self.cipher), aes=AES)
        with self.assertRaises(main.MegaQuota):
            main.mega_fetch(self.link, self.dir/"o", self.task, "riddick", self.root, api=self.api, opener=FakeOpener(self.cipher, cut=0), aes=AES)

    def test_cancel_removes_partial(self):
        op = FakeOpener(self.cipher, cut=600000)
        with self.assertRaises(ConnectionError):
            main.mega_fetch(self.link, self.dir/"o", self.task, "riddick", self.root, api=self.api, opener=op, aes=AES)
        self.task.stop.set()
        with self.assertRaises(main.Stop):
            main.mega_fetch(self.link, self.dir/"o", self.task, "riddick", self.root, api=self.api, opener=op, aes=AES)
        self.assertFalse((self.root/".partial/riddick-AbCdEf12.part").exists())


class PauseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_pause_then_resume_now(self):
        task = main.Task("riddick", "R", main.ORDER)
        calls, seen = [], []

        def fetch(*a):
            calls.append(1)
            if len(calls) == 1:
                raise main.MegaQuota("509")
            return 42
        t = threading.Thread(target=lambda: seen.append(main.mega_with_pause("https://mega.nz/file/AbCdEf12#x", None, task, "riddick", self.root, fetch=fetch, pause=3600)))
        t.start()
        for _ in range(100):
            if task.paused_until:
                break
            time.sleep(.02)
        self.assertIn("Пауза — ліміт MEGA", task.status)
        self.assertGreater(task.snapshot()["paused_until"], time.time()+3000)
        task.resume.set()   # «Продовжити зараз»
        t.join(10)
        self.assertEqual(seen, [42])
        self.assertEqual(task.paused_until, 0)

    def test_cancel_during_pause(self):
        task = main.Task("riddick", "R", main.ORDER)
        partial = self.root/".partial"
        partial.mkdir()
        (partial/"riddick-AbCdEf12.part").write_bytes(b"x")

        def fetch(*a):
            raise main.MegaQuota("509")
        threading.Timer(.2, task.stop.set).start()
        link = "https://mega.nz/file/AbCdEf12#"+base64.urlsafe_b64encode(b"\1"*32).decode().rstrip("=")
        with self.assertRaises(main.Stop):
            main.mega_with_pause(link, None, task, "riddick", self.root, fetch=fetch, pause=3600)
        self.assertFalse((partial/"riddick-AbCdEf12.part").exists())

    def test_mediafire_message(self):
        from urllib.error import HTTPError
        task = main.Task("g", "G", main.ORDER)
        with mock.patch.object(main, "sources", lambda uid: [("MediaFire", "https://www.mediafire.com/file/abc/x.zip/file")]), \
                mock.patch.object(main, "page", side_effect=HTTPError("u", 403, "Forbidden", {}, None)):
            with self.assertRaisesRegex(ValueError, "MediaFire вимагає перевірку в браузері"):
                main.download(main.__dict__.get("x", "0"*36), self.root/"a.zip", task, "")


if __name__ == "__main__":
    unittest.main()
