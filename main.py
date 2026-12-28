import ssl, asyncio, json, os, re, shutil, shlex, subprocess, sys, tempfile, zipfile, tarfile, time, threading, logging, hashlib, base64
from datetime import datetime
from pathlib import Path
from html import unescape
from urllib.parse import urlsplit, quote
from urllib.request import build_opener, HTTPSHandler, HTTPRedirectHandler, Request

try:
    import decky
    log = decky.logger
except Exception:  # поза Decky (тести, скрипт запуску)
    decky = None
    log = logging.getLogger("OldGames")



def plugin_version(base=None):
    """Версія з package.json поруч із main.py (у копії-скрипті запуску package.json немає)."""
    try:
        return json.loads((Path(base or Path(__file__).resolve().parent)/"package.json").read_text("utf8"))["version"]
    except Exception:
        return "0.9.2"


VERSION = plugin_version()
SITE = "https://oldgamesdownload.com/"
HOME = Path.home()
ROOT = HOME/"Games"/"OldGames"
STEAM = HOME/".local/share/Steam"
DB = ROOT/"library.json"
RUNNER = ROOT/"oldgames-run.py"
# Одна тека плагіна: усе, що OldGames створює на внутрішньому диску, лежить лише в ROOT
# (library.json, play-*, oldgames-run.py, значки, launch.log, tools, saves, cache, logs, tmp, backups).
# Поза ROOT — лише теки Decky (~/homebrew/*/OldGames) та ігри на вибраному носії (<носій>/Games/OldGames/<key>).
SUBDIRS = ("tools", "saves", "cache", "logs", "tmp", "backups")
RESERVED = set(SUBDIRS) | {"_old"}
LEGACY_TOOLS = ".local/share/OldGames/tools"  # до 0.9.0; переноситься в ROOT/tools на старті


def plugin_path(*parts):
    return ROOT.joinpath(*parts)
GIB = 1024**3
MIB = 1024**2
KEY_RE = re.compile(r"[A-Za-z0-9_-]+")
NO_PROTON = "Proton не знайдено. Встановіть Proton у Steam (Налаштування → Сумісність) або через ProtonUp-Qt."


async def emit(event, *args):
    if decky is not None and hasattr(decky, "emit"):
        try:
            await decky.emit(event, *args)
        except Exception as e:
            log.warning("OldGames emit %s: %r", event, e)


# ---------------------------------------------------------------- мережа

def check(url):
    p = urlsplit(url)
    if p.scheme != "https" or not any(p.hostname == h or (p.hostname or "").endswith("."+h) for h in ("gamesdb.launchbox-app.com", "images.launchbox-app.com", "oldgamesdownload.com", "archive.org", "mediafire.com", "mediafireusercontent.com")):
        raise ValueError("Джерело не підтримується")
    return url


class Redirect(HTTPRedirectHandler):
    def redirect_request(self, r, f, c, m, h, u):
        return super().redirect_request(r, f, c, m, h, check(u))


def tls_context():
    for path in ("/etc/ssl/certs/ca-certificates.crt", "/etc/ssl/cert.pem"):
        if Path(path).is_file():
            return ssl.create_default_context(cafile=path)
    return ssl.create_default_context()


def fetch(url):
    return build_opener(Redirect, HTTPSHandler(context=tls_context())).open(Request(check(url), headers={"User-Agent": f"Mozilla/5.0 (X11; Linux x86_64) OldGames/{VERSION}"}), timeout=45)


def page(url):
    with fetch(url) as f:
        return f.read(5000000).decode("utf8", "replace")


def catalog(s):
    out = {}
    for key, body in re.findall(r'href="https://oldgamesdownload.com/game/([\w-]+)/"[^>]*>(.*?)</a>', s, re.S):
        pic = re.search(r'src="(https://oldgamesdownload.com/[^"]+)"', body)
        title = re.search(r'alt="([^"]+)"', body)
        if pic and title:
            out[key] = dict(key=key, title=unescape(title[1]).removesuffix(" Game Cover"), pic=pic[1])
    return list(out.values())


def files(s):
    result = []
    for part in re.findall(r'data-platform="windows"(.*?)</section>', s, re.S):
        for uid, name in re.findall(r'game-file-link" href="https://oldgamesdownload.com/file/([a-f0-9-]+)/".*?game-file-name">([^<]+)', part, re.S):
            if name.lower().endswith(".zip"):
                result.append([uid, unescape(name)])
    return result


def sources(uid):
    if not re.fullmatch(r"[a-f0-9-]{36}", uid):
        raise ValueError("Невірний ID")
    return parse_sources(page(SITE+"file/"+uid+"/"))


def parse_sources(s):
    out = []
    for raw in re.findall(r'primary-btn" href="([^"]+)', s):
        link = unescape(raw)
        p = urlsplit(link)
        if p.scheme != "https" or p.username or p.port:
            continue
        if p.hostname in ("www.mediafire.com", "mediafire.com"):
            out.append(("MediaFire", link))
        elif p.hostname in ("mega.co.nz", "mega.nz", "www.mega.nz", "www.mega.co.nz"):
            old = re.fullmatch(r"!([\w-]+)!([\w-]+)", p.fragment)
            if old:
                link = f"https://mega.nz/file/{old[1]}#{old[2]}"
            if re.fullmatch(r"https://(?:www\.)?mega.nz/file/[\w-]+#[\w-]+", link):
                out.append(("MEGA", link))
        elif p.hostname == "archive.org" and p.path.startswith("/download/"):
            out.append(("Internet Archive", link))
    return out


def metadata(body):
    def get(pattern):
        m = re.search(pattern, body)
        return unescape(m[1]).strip() if m else ""
    genre = get(r'<a href="https://oldgamesdownload.com/genre/[^"]+/"[^>]*>([^<]+)')
    names = {"Racing": "Перегони", "Action": "Екшн", "Adventure": "Пригоди", "Sports": "Спорт", "Simulation": "Симулятор", "Strategy": "Стратегія", "Puzzle": "Головоломка", "Shooter": "Шутер", "Role-Playing": "Рольова гра", "Platformer": "Платформер", "Fighting": "Файтинг"}
    shots = re.findall(r'https://oldgamesdownload.com/wp-content/uploads/images/screenshot/[^"\s<>?]+?\.(?:webp|jpg|png)', body)
    windows = body.partition('data-platform="windows"')[2].partition('</section>')[0]
    size = re.search(r'game-file-size">([^<]+)', windows if "game-file-size" in windows else body)
    return dict(hero=next(iter(dict.fromkeys(shots)), ''), year=get(r'game-platform-year">\((\d{4})'), genre=names.get(genre, genre), size=size[1].replace('GB', 'ГБ').replace('MB', 'МБ').replace('KB', 'КБ').replace('.', ',') if size else "")


# ---------------------------------------------------------------- самооновлення (GitHub Releases)

UPDATE_REPO = "olliolliolli/oldgames"
UPDATE_API = f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
UPDATE_ASSET = "OldGames.zip"
GH_HOSTS = ("api.github.com", "github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")


def version_key(v):
    """Semver: «v0.9.2», «0.10.0-beta.1» → ключ для порівняння (реліз > передреліз)."""
    m = re.match(r"^\s*v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?\s*$", str(v or ""))
    if not m:
        raise ValueError(f"Некоректна версія: {v}")
    pre = m[4]
    parts = tuple((0, int(x), "") if x.isdigit() else (1, 0, x) for x in pre.split(".")) if pre else ()
    return (int(m[1]), int(m[2]), int(m[3]), 0 if pre else 1, parts)


def is_newer(latest, current):
    return version_key(latest) > version_key(current)


class GHRedirect(HTTPRedirectHandler):
    def redirect_request(self, r, f, c, m, h, u):
        if urlsplit(u).scheme != "https" or urlsplit(u).hostname not in GH_HOSTS:
            raise ValueError("GitHub переспрямував на невідомий хост")
        return super().redirect_request(r, f, c, m, h, u)


def gh_get(url, limit=2000000):
    if urlsplit(url).scheme != "https" or urlsplit(url).hostname not in GH_HOSTS:
        raise ValueError("Невідома адреса оновлення")
    req = Request(url, headers={"User-Agent": "OldGames-Decky", "Accept": "application/vnd.github+json"})
    with build_opener(GHRedirect, HTTPSHandler(context=tls_context())).open(req, timeout=10) as f:
        return f.read(limit)


def update_error(e):
    from urllib.error import HTTPError, URLError
    if isinstance(e, HTTPError):
        if e.code == 404:
            return "Релізів OldGames ще немає"
        if e.code in (403, 429):
            return "GitHub тимчасово обмежив запити. Спробуйте за кілька хвилин."
        return f"GitHub відповів помилкою {e.code}"
    if isinstance(e, (URLError, OSError, TimeoutError)):
        return "Немає з’єднання з мережею або GitHub недоступний"
    return str(e) or type(e).__name__


def parse_release(data):
    """Відповідь /releases/latest → версія, адреса OldGames.zip, sha256 (digest або окремий асет)."""
    if not isinstance(data, dict) or not data.get("tag_name"):
        raise ValueError("Релізів OldGames ще немає")
    latest = str(data["tag_name"]).lstrip("vV")
    version_key(latest)
    assets = {a.get("name"): a for a in data.get("assets") or [] if isinstance(a, dict)}
    asset = assets.get(UPDATE_ASSET)
    if not asset or not asset.get("browser_download_url"):
        raise ValueError(f"У релізі {latest} немає {UPDATE_ASSET}")
    if urlsplit(asset["browser_download_url"]).hostname not in GH_HOSTS:
        raise ValueError("Асет оновлення не на GitHub")
    digest = str(asset.get("digest") or "")
    sha = digest.split(":", 1)[1].lower() if digest.lower().startswith("sha256:") else ""
    if sha and not re.fullmatch(r"[0-9a-f]{64}", sha):
        sha = ""
    sha_asset = assets.get(UPDATE_ASSET+".sha256")
    notes = str(data.get("body") or "").strip()
    return dict(latest=latest, url=asset["browser_download_url"], sha256=sha, sha_url=(sha_asset or {}).get("browser_download_url", ""),
                notes=notes[:1200]+("…" if len(notes) > 1200 else ""), page=data.get("html_url", ""), published=data.get("published_at", ""))


def check_release(current, get=gh_get):
    rel = parse_release(json.loads(get(UPDATE_API).decode("utf8")))
    if not rel["sha256"] and rel["sha_url"]:
        try:
            tok = get(rel["sha_url"], 4096).decode("utf8", "replace").split()
            if tok and re.fullmatch(r"[0-9a-fA-F]{64}", tok[0]):
                rel["sha256"] = tok[0].lower()
        except Exception as e:
            log.warning("OldGames update sha256: %r", e)
    rel.pop("sha_url", None)
    return dict(rel, current=current, newer=is_newer(rel["latest"], current))


def parse_size(text):
    """«1019,07 МБ» → байти (оцінка для MEGA та інсталятора)."""
    m = re.search(r"([\d.,]+)\s*([КKМMГG])", text or "")
    if not m:
        return 0
    try:
        value = float(m[1].replace(",", "."))
    except ValueError:
        return 0
    return int(value*{"К": 1024, "K": 1024, "М": MIB, "M": MIB, "Г": GIB, "G": GIB}[m[2]])


# ---------------------------------------------------------------- носії, Proton

class Stop(Exception):
    pass


def drives():
    result = {"internal": ROOT}
    for path in Path("/run/media/deck").glob("*"):
        if path.is_mount() and os.access(path, os.W_OK):
            result[str(path)] = path/"Games/OldGames"
    return result


def space(path):
    path = Path(path)
    while not path.exists():
        path = path.parent
    return shutil.disk_usage(path).free


def storage():
    return sorted([dict(data=k, path=str(v), label=("Внутрішній SSD" if k == "internal" else Path(k).name)+f" · {space(v)/GIB:.1f} ГіБ вільно", free=space(v)) for k, v in drives().items()], key=lambda d: -d["free"])


def drive(key):
    root = drives().get(key or "internal")
    if not root:
        raise ValueError("Підключіть вибраний носій")
    return root


def check_key(k):
    if not isinstance(k, str) or not KEY_RE.fullmatch(k) or k.lower() in RESERVED or k.lower().startswith(("tmp", "play-")):
        raise ValueError("Некоректний ідентифікатор гри")
    return k


def game_dir(row, k):
    """Тека гри, що належить OldGames: без симлінків, рівно на один рівень під коренем носія."""
    check_key(k)
    root = Path(drive(row.get("disk", "internal"))).resolve()
    d = root/k
    if d.is_symlink() or not d.is_dir() or d.resolve().parent != root:
        raise ValueError("Шлях не належить OldGames")
    return d


def mega_tool():
    return shutil.which(str(plugin_path("tools", "usr", "bin", "megadl"))) or shutil.which("megadl") or shutil.which("mega-get")


def migrate_legacy_tools():
    """~/.local/share/OldGames/tools → ROOT/tools; порожні старі теки прибираються."""
    old = HOME/LEGACY_TOOLS
    if old.is_symlink() or not old.is_dir():
        return False
    new = plugin_path("tools")
    new.mkdir(parents=True, exist_ok=True)
    for item in list(old.iterdir()):
        dest = new/item.name
        if dest.exists() or dest.is_symlink():
            continue
        shutil.move(str(item), str(dest))
    for d in (old, old.parent):
        try:
            d.rmdir()
        except OSError:
            break
    return True


def tools():
    return {str(p.parent.name): p for base in (STEAM/"steamapps/common", STEAM/"compatibilitytools.d") for p in base.glob("*/proton") if p.is_file()}


def pick_proton(wanted, default, available):
    """(назва, шлях, чи це запасний варіант). Якщо вибраного Proton немає — беремо доступний."""
    for name in (wanted, default):
        if name and name in available:
            return name, available[name], name != (wanted or default)
    if not available:
        raise ValueError(NO_PROTON)
    rank = lambda n: (0 if n.startswith("Proton - Experimental") else 1 if n.startswith("GE-Proton") else 2 if "proton" in n.lower() else 3, n)
    name = sorted(available, key=rank)[0]
    return name, available[name], True


def wineserver(proton):
    for sub in ("files/bin/wineserver", "dist/bin/wineserver"):
        p = Path(proton).parent/sub
        if p.is_file():
            return p
    return None


def local():
    return {p.name: p for p in (HOME/"Downloads").glob("*") if p.suffix.lower() == ".zip" and p.is_file()}


STOP_WORDS = {"the", "a", "an", "of", "and", "win", "windows", "en", "eng", "pc", "preinstalled", "iso", "setup", "installer", "zip", "rip", "game", "gog"}


def _words(text):
    text = unescape(text or "").lower().replace("&", " and ").replace("_", " ")
    return {w for w in re.sub(r"[^\w]+", " ", text).split() if w not in STOP_WORDS and not w.isdigit()} or set(re.sub(r"[^\w]+", " ", text).split())


def zip_inspect(path, title=""):
    """Чи схожий ZIP з ~/Downloads на гру: є EXE/ISO/MSI і це не архів плагіна Decky/збірка коду."""
    path = Path(path)
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()[:60000]
    except (zipfile.BadZipFile, OSError):
        return dict(name=path.name, size=0, games=0, plugin=False, match=False, ok=False, reason="пошкоджений ZIP")
    names = [i.filename.replace("\\", "/").lower() for i in infos]
    base = [n.rsplit("/", 1)[-1] for n in names]
    games = sum(1 for n in base if n.endswith((".exe", ".iso", ".msi")))
    plugin = "plugin.json" in base and any(n.endswith(("main.py", "dist/index.js")) for n in names)
    code = any(n in ("package.json", "pyproject.toml", "setup.py", "cargo.toml", "makefile") for n in base)
    want = _words(title)
    match = bool(want) and len(want & _words(path.stem)) >= max(1, int(len(want)*0.6+0.5))
    reason = "архів плагіна Decky" if plugin else "немає EXE/ISO/MSI" if not games else "схоже на код або збірку" if code and not match else ""
    return dict(name=path.name, size=sum(i.file_size for i in infos), games=games, plugin=plugin, match=match, ok=not reason, reason=reason)


def safe():
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        raise ValueError("Потрібен запуск Decky без root")


def dir_size(path):
    total = 0
    for base, dirs, names in os.walk(path, followlinks=False):
        for n in names:
            try:
                st = os.lstat(os.path.join(base, n))
                if not os.path.islink(os.path.join(base, n)):
                    total += st.st_size
            except OSError:
                pass
    return total


def clean_env():
    env = os.environ.copy()
    for k in ("LD_LIBRARY_PATH", "LD_PRELOAD", "PYTHONHOME", "PYTHONPATH"):
        env.pop(k, None)
    return env


# ---------------------------------------------------------------- задача з етапами

ORDER = ["download", "unpack", "disc", "install", "detect", "steam"]
WEIGHTS = {"download": 45, "unpack": 20, "disc": 10, "install": 20, "detect": 3, "steam": 2}
STAGE_NAMES = {"download": "Завантаження", "unpack": "Розпакування", "disc": "Читання ISO", "install": "Встановлення", "detect": "Пошук гри", "steam": "Додавання в Steam"}


class Task:
    """Одна смуга прогресу: етапи з вагами, percent монотонно зростає."""

    def __init__(self, key, title, stages):
        self.id = f"{key}-{int(time.time()*1000)}"
        self.key, self.title = key, title
        self.stages = [s for s in ORDER if s in stages]
        self.stage = self.stages[0] if self.stages else ""
        self.stage_pct = None
        self.bytes = self.total = 0
        self.rate = 0.0
        self.status = ""
        self.error = None
        self.warning = None
        self.finished = False
        self.stop = threading.Event()
        self.rev = 0
        self._best = 0

    def begin(self, stage, status=""):
        if stage not in self.stages:
            self.stages = [s for s in ORDER if s in self.stages or s == stage]
        self.stage, self.stage_pct, self.bytes, self.total, self.rate = stage, None, 0, 0, 0.0
        self.status = status or STAGE_NAMES[stage]+"…"
        self.rev += 1

    def drop(self, *stages):
        for s in stages:
            if s in self.stages and s != self.stage:
                self.stages.remove(s)
        self.rev += 1

    def set(self, pct=None, status=None, **kw):
        if pct is not None:
            self.stage_pct = max(0.0, min(1.0, float(pct)))
        if status is not None:
            self.status = status
        for k, v in kw.items():
            setattr(self, k, v)
        self.rev += 1

    @property
    def percent(self):
        if self.finished and not self.error:
            return 100
        total = sum(WEIGHTS[s] for s in self.stages) or 1
        idx = self.stages.index(self.stage) if self.stage in self.stages else 0
        done = sum(WEIGHTS[s] for s in self.stages[:idx])
        cur = WEIGHTS.get(self.stage, 0)*(self.stage_pct or 0)
        self._best = max(self._best, min(99, int(100*(done+cur)/total)))
        return self._best

    def finish(self, error=None, warning=None, status=None):
        self.finished = True
        self.error = error
        if warning:
            self.warning = warning
        self.status = status or error or warning or "Готово"
        self.rev += 1

    def snapshot(self):
        idx = self.stages.index(self.stage) if self.stage in self.stages else 0
        return dict(id=self.id, key=self.key, title=self.title, stage=self.stage, stage_name=STAGE_NAMES.get(self.stage, ""),
                    stages=[dict(id=s, name=STAGE_NAMES[s], weight=WEIGHTS[s], state="done" if (i < idx or (self.finished and not self.error)) else "active" if i == idx and not self.finished else "error" if i == idx and self.error else "wait") for i, s in enumerate(self.stages)],
                    stage_pct=None if self.stage_pct is None else round(self.stage_pct, 3), percent=self.percent, bytes=self.bytes, total=self.total,
                    rate=round(self.rate, 2), status=self.status, error=self.error, warning=self.warning, finished=self.finished)


def guard(task, path):
    if task.stop.is_set():
        raise Stop("Скасовано")
    if space(path) < GIB:
        raise Stop("Мало місця. Виберіть інший диск.")


def report(task, label, size, start, total=0):
    rate = size/max(.1, time.monotonic()-start)/MIB
    task.set(pct=min(.99, size/total) if total else None, status=f"{label} · {size/MIB:.1f} МіБ · {rate:.1f} МіБ/с", bytes=size, total=total, rate=rate)


# ---------------------------------------------------------------- завантаження

def transfer(label, url, src, task, estimate=0):
    start = time.monotonic()
    if label == "MEGA":
        tool = mega_tool()
        if not tool:
            raise ValueError("потрібен megadl")
        with tempfile.TemporaryDirectory(dir=src.parent) as tmp:
            args = [tool, "--ignore-config-file", "--no-progress", "--path", tmp, url] if tool.endswith("megadl") else [tool, url, tmp]
            with tempfile.TemporaryFile(dir=src.parent) as err:
                p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err, env=clean_env())
                try:
                    last = start
                    prev = 0
                    while p.poll() is None:
                        guard(task, src.parent)
                        try:
                            size = sum(x.stat().st_blocks*512 for x in Path(tmp).iterdir() if x.is_file())
                        except FileNotFoundError:
                            continue
                        if size != prev:
                            last = time.monotonic()
                        prev = size
                        if time.monotonic()-last > 150:
                            raise ValueError("сервер не передає дані")
                        if time.monotonic()-start > 6*3600:
                            raise ValueError("завантаження триває понад 6 годин")
                        report(task, label, size, start, estimate)
                        task.stop.wait(.5)
                    if p.returncode:
                        err.seek(0)
                        text = err.read(6000).lower()
                        if b'quota' in text or b'509' in text:
                            raise ValueError("вичерпано ліміт MEGA")
                        raise ValueError("файл недоступний або перервано з’єднання")
                finally:
                    if p.poll() is None:
                        p.kill()
                        p.wait()
            paths = list(Path(tmp).iterdir())
            if len(paths) != 1 or paths[0].is_symlink() or not paths[0].is_file():
                raise ValueError("не отримано файл")
            paths[0].rename(src)
        return
    if label == "MediaFire" and urlsplit(url).hostname in ("mediafire.com", "www.mediafire.com"):
        match = re.search(r'href="(https://download[\w.-]*\.mediafire(?:usercontent)?\.com/[^"]+)"', page(url))
        if not match:
            raise ValueError("потрібна перевірка в браузері")
        url = unescape(match[1])
    with fetch(url) as f, src.open("wb") as w:
        total = int(f.headers.get("Content-Length") or 0) or estimate
        if total+GIB > space(src.parent):
            raise Stop("Недостатньо місця для архіву")
        while block := f.read(MIB):
            guard(task, src.parent)
            if not w.tell() and not block.startswith(b"PK"):
                raise ValueError("відповідь не ZIP")
            w.write(block)
            report(task, label, w.tell(), start, total)


def download(uid, src, task, preferred, estimate=0):
    errors = []
    for label, url in sorted(sources(uid), key=lambda x: x[0] != "MEGA"):
        if preferred and preferred != label:
            continue
        guard(task, src.parent)
        task.set(status=f"{label} · підключення…")
        try:
            transfer(label, url, src, task, estimate)
            if not zipfile.is_zipfile(src):
                raise ValueError("некоректний ZIP")
            return
        except Stop:
            raise
        except Exception as e:
            src.unlink(missing_ok=True)
            reason = str(e) if isinstance(e, ValueError) else str(getattr(e, "code", type(e).__name__))
            if reason == "403":
                reason = "відкрийте в браузері для підтвердження"
            errors.append(label+" — "+reason)
    raise ValueError((" / ".join(errors) or "Джерело не підтримується")+". Доступний імпорт ZIP.")


# ---------------------------------------------------------------- розпакування

def safe_name(name, source="ZIP"):
    """Нормалізує шлях з архіву: \\ → /, без абсолютних шляхів і «..». Повертає частини шляху."""
    name = name.replace("\\", "/")
    while name.startswith("./"):
        name = name[2:]
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        raise ValueError(f"Небезпечний шлях у {source}")
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if ".." in parts:
        raise ValueError(f"Небезпечний шлях у {source}")
    return parts


def extract_disc(image, dest, task, done=0, total=0):
    tar = shutil.which("bsdtar")
    if not tar:
        raise ValueError("Для ISO потрібен bsdtar")
    dest.mkdir(exist_ok=True)
    with subprocess.Popen([tar, "-cf", "-", "@"+str(image)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=clean_env()) as proc:
        try:
            with tarfile.open(fileobj=proc.stdout, mode="r|") as stream:
                count = 0
                size = 0
                for member in stream:
                    guard(task, dest)
                    if not member.isfile():
                        continue
                    parts = safe_name(member.name, "ISO")
                    if not parts:
                        continue
                    size += member.size
                    count += 1
                    if count > 60000 or size > 60*GIB or member.size+GIB > space(dest):
                        raise Stop("Замало місця або завеликий образ ISO")
                    target = dest.joinpath(*parts)
                    if target.exists() or target.is_symlink():
                        continue  # дублікат запису в ISO (різні сесії/імена) — лишаємо перший
                    target.parent.mkdir(exist_ok=True, parents=True)
                    with stream.extractfile(member) as inp, target.open("xb") as out:
                        while data := inp.read(MIB):
                            if task.stop.is_set():
                                raise Stop("Скасовано")
                            out.write(data)
                            done += len(data)
                            if total:
                                task.set(pct=min(.99, done/total))
            proc.stdout.close()
            if proc.wait(timeout=10) and not exes(dest):
                raise ValueError("Не вдалося прочитати ISO")
        finally:
            if proc.poll() is None:
                proc.kill()
    return done


def unpack(src, dest, task):
    with zipfile.ZipFile(src) as z:
        entries = z.infolist()
        total = sum(i.file_size for i in entries)
        if len(entries) > 60000 or total > min(60*GIB, space(dest)-GIB):
            raise ValueError(f"Для розпакування потрібно {total/GIB:.1f} ГіБ і 1 ГіБ запасу. Ліміт 60 ГіБ та 60000 файлів.")
        plan = []
        seen = set()
        for i in entries:
            parts = safe_name(i.filename)
            if parts and parts[0].lower() == "prefix":
                raise ValueError("Небезпечний шлях у ZIP")
            if not parts:
                continue
            key = "/".join(parts)
            if key in seen:
                continue  # дублікат запису в ZIP
            seen.add(key)
            plan.append((i, parts))
        size = 0
        for i, parts in plan:
            guard(task, dest)
            target = dest.joinpath(*parts)
            if i.is_dir() or i.filename.replace("\\", "/").endswith("/"):
                target.mkdir(exist_ok=True, parents=True)
                continue
            target.parent.mkdir(exist_ok=True, parents=True)
            with z.open(i) as inp, target.open("wb") as out:
                while data := inp.read(MIB):
                    if task.stop.is_set():
                        raise Stop("Скасовано")
                    out.write(data)
                    size += len(data)
                    task.set(pct=size/max(total, 1), bytes=size, total=total)
    images = sorted(f for f in dest.rglob("*") if f.is_file() and not f.is_symlink() and f.suffix.lower() == ".iso")
    if images and not exes(dest):
        task.begin("disc", "Читання ISO…")
        total = sum(f.stat().st_size for f in images) or 1
        done = 0
        for index, image in enumerate(images, 1):
            task.set(status=f"Читання ISO · {index}/{len(images)}")
            done = extract_disc(image, dest/f"Disc-{index}", task, done, total)
            image.unlink(missing_ok=True)  # образ уже розпаковано — звільняємо місце
    else:
        task.drop("disc")
    if not exes(dest) and not any(p.suffix.lower() == ".msi" for p in dest.rglob("*")):
        raise ValueError("EXE не знайдено. Потрібна ручна інсталяція.")


def exes(folder):
    folder = Path(folder)
    base = folder.resolve()
    return sorted(str(p.relative_to(folder)).replace("\\", "/") for p in folder.rglob("*") if p.suffix.lower() == ".exe" and not p.is_symlink() and p.is_file() and p.resolve().is_relative_to(base))


# ---------------------------------------------------------------- класифікація

SIGNATURES = [(b"Inno Setup Setup Data", "inno"), (b"InnoSetupLdrWindow", "inno"), (b"Nullsoft Install System", "nsis"), (b"NullsoftInst", "nsis"),
              (b"InstallShield", "installshield"), (b"WiseMain", "wise"), (b"Setup Factory", "setupfactory"), (b"Smart Install Maker", "sim")]
SILENT = {"inno", "nsis", "msi"}
INSTALLER_NAME = re.compile(r"^(setup|install|installer|autorun|setup[-_ ].+|.+[-_ ]setup|.+[-_ ]installer)\.(exe|msi)$", re.I)
UNINSTALLER = re.compile(r"^(unins\d*|uninst.*|uninstall.*)\.exe$", re.I)
JUNK = re.compile(r"unins|redist|dxsetup|dxwebsetup|directx|dotnet|netfx|crashre|crashsend|crashpad|bugreport|physx|oalinst|wmfdist|ue4prereq|setup|install|config|settings|register|updat|patch|readme|manual|^help|^steam\.exe$|^autorun", re.I)
SYSTEM_DIRS = {"common files", "internet explorer", "windows media player", "windows nt", "steam", "windowspowershell", "microsoft.net", "windows defender", "windows mail", "windows photo viewer", "windows sidebar", "windows journal", "msbuild", "reference assemblies", "windowsapps"}
TECH_NAMES = {"inno": "Inno Setup", "nsis": "NSIS", "msi": "Windows Installer (MSI)", "installshield": "InstallShield", "wise": "Wise", "setupfactory": "Setup Factory", "sim": "Smart Install Maker", "unknown": "невідомий інсталятор"}


def exe_tech(path):
    """Тип інсталятора за сигнатурами в перших 4 МБ EXE (Inno/NSIS/InstallShield/…), інакше None."""
    path = Path(path)
    if path.suffix.lower() == ".msi":
        return "msi"
    try:
        with open(path, "rb") as f:
            head = f.read(4*MIB)
    except OSError:
        return None
    if head[:2] != b"MZ":
        return None
    for sig, tech in SIGNATURES:
        if sig in head:
            return tech
    return None


def _autorun_targets(folder, outside):
    out = set()
    for inf in outside:
        if inf.name.lower() != "autorun.inf":
            continue
        try:
            text = inf.read_text("latin-1")
        except OSError:
            continue
        m = re.search(r"^\s*open\s*=\s*\"?([^\"\r\n]+?)\"?\s*(?:\s/.*)?$", text, re.I | re.M)
        if m:
            rel = m[1].strip().replace("\\", "/").split(" ")[0]
            target = _ci_child(inf.parent, rel)
            if target:
                out.add(target)
    return out


def _ci_child(base, rel):
    cur = Path(base)
    for part in [p for p in rel.replace("\\", "/").split("/") if p]:
        if part == "..":
            return None
        try:
            names = [c.name for c in cur.iterdir()]
        except OSError:
            return None
        name = part if part in names else next((n for n in names if n.lower() == part.lower()), None)
        if name is None:
            return None
        cur = cur/name
    return cur


def _walk_outside_prefix(folder):
    for p in Path(folder).iterdir():
        if p.name == "prefix" or p.is_symlink():
            continue
        if p.is_file():
            yield p
        elif p.is_dir():
            for q in p.rglob("*"):
                if not q.is_symlink() and q.is_file():
                    yield q


def archive_hint(name):
    name = name or ""
    if re.search(r"pre[-_ ]?install", name, re.I):
        return "preinstalled"
    if re.search(r"(^|[^a-z])iso([^a-z]|$)", name, re.I):
        return "iso"
    if re.search(r"setup|install", name, re.I):
        return "installer"
    return ""


def classify(folder, archive=""):
    """Що лежить у теці гри: готова гра, інсталятор чи невідомо.
    Сигнали: ім'я архіву (_Preinstalled_/_ISO_/Setup), сигнатури EXE, AUTORUN.INF, структура."""
    folder = Path(folder)
    if not archive:
        archive = " ".join(p.name for p in folder.iterdir() if p.is_dir() and p.name != "prefix" and not p.name.startswith("Disc-"))
    hint = archive_hint(archive)
    outside = list(_walk_outside_prefix(folder))
    autorun = _autorun_targets(folder, outside)
    candidates = [p for p in outside if p.suffix.lower() in (".exe", ".msi")]
    candidates.sort(key=lambda p: (len(p.relative_to(folder).parts), p.name.lower()))
    installers, games = [], []
    for n, p in enumerate(candidates):
        rel = str(p.relative_to(folder)).replace("\\", "/")
        if UNINSTALLER.match(p.name):
            continue
        tech = exe_tech(p) if (p.suffix.lower() == ".msi" or n < 40) else None
        if tech == "installshield" or (not tech and re.match(r"setup\.exe$", p.name, re.I) and any((p.parent/x).exists() or _ci_child(p.parent, x) for x in ("data1.cab", "data1.hdr", "setup.inx"))):
            tech = "installshield"
        if tech or INSTALLER_NAME.match(p.name) or p in autorun:
            installers.append(dict(path=rel, tech=tech or "unknown", autorun=p in autorun, size=p.stat().st_size, depth=len(p.relative_to(folder).parts)))
        elif not JUNK.search(p.name):
            games.append(p)
    games.sort(key=lambda p: (not any(x.suffix.lower() == ".dll" for x in p.parent.iterdir()), len(p.relative_to(folder).parts), -p.stat().st_size))
    installers.sort(key=lambda d: (not d["autorun"], d["tech"] == "unknown", d["depth"], not re.match(r"(setup|install)", d["path"].split("/")[-1], re.I), d["path"].lower()))
    discs = [p.name for p in folder.iterdir() if p.is_dir() and p.name.startswith("Disc-")]
    big_data = bool(installers) and any(x.suffix.lower() in (".bin", ".cab") and x.stat().st_size > 50*MIB for x in (folder/installers[0]["path"]).parent.iterdir() if x.is_file())
    if hint == "preinstalled" and games:
        kind = "game"
    elif installers and (hint in ("iso", "installer") or not games or installers[0]["autorun"] or big_data or discs):
        kind = "installer"
    elif games:
        kind = "game"
    else:
        kind = "unknown"
    info = dict(kind=kind, hint=hint, archive=archive, discs=discs,
                exe=str(games[0].relative_to(folder)).replace("\\", "/") if games else "",
                games=[str(p.relative_to(folder)).replace("\\", "/") for p in games[:20]],
                installers=installers[:10], installer="", tech="")
    if kind == "installer":
        info["installer"] = installers[0]["path"]
        tech = installers[0]["tech"]
        if tech == "installshield" and (folder/installers[0]["path"]).parent.joinpath("setup.iss").exists():
            tech = "installshield-iss"
        info["tech"] = tech
    return info


def is_installer(path):
    path = Path(path)
    if UNINSTALLER.match(path.name):
        return False
    return bool(INSTALLER_NAME.match(path.name) or (path.is_file() and exe_tech(path)))


def silent_capable(tech):
    return tech in SILENT or tech == "installshield-iss"


def installer_command(tech, installer, key, drive_c):
    """Аргументи тихого встановлення в C:\\Games\\<key>."""
    target = "C:\\Games\\"+key
    win = "Z:"+str(installer).replace("/", "\\")
    if tech == "inno":
        return [str(installer), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/DIR="+target, "/LOG=C:\\og-install.log"]
    if tech == "nsis":
        return [str(installer), "/S", "/D="+target]
    if tech == "msi":
        return ["msiexec", "/i", win, "/qn", "TARGETDIR="+target, "INSTALLDIR="+target]
    if tech == "installshield-iss":
        return [str(installer), "/s", "/f1"+"Z:"+str(Path(installer).parent/"setup.iss").replace("/", "\\")]
    raise ValueError("Цей інсталятор не підтримує тихе встановлення")


# ---------------------------------------------------------------- програми й пошук встановленої гри

def _is_system(rel_in_root):
    first = rel_in_root.split("/")[0].lower()
    return first in SYSTEM_DIRS or first.startswith("windows ")


def list_programs(folder):
    """EXE гри: поза префіксом + встановлені в префікс (без steam.exe, Windows-компонентів тощо)."""
    folder = Path(folder)
    base = folder.resolve()
    out = []
    for d in folder.iterdir():
        if d.name == "prefix" or d.is_symlink():
            continue
        for p in ([d] if d.is_file() else d.rglob("*")):
            if p.suffix.lower() == ".exe" and not p.is_symlink() and p.is_file() and p.resolve().is_relative_to(base):
                out.append(str(p.relative_to(folder)).replace("\\", "/"))
    drive_c = folder/"prefix/pfx/drive_c"
    for name in ["Program Files", "Program Files (x86)", "Games", "GOG Games"]:
        root = drive_c/name
        if root.is_dir() and not root.is_symlink():
            for x in exes(root):
                if _is_system(x) or x.split("/")[-1].lower() == "steam.exe":
                    continue
                out.append(str((root/x).relative_to(folder)).replace("\\", "/"))
    return sorted(dict.fromkeys(out))


def valid_exe(folder, rel):
    folder = Path(folder)
    if not isinstance(rel, str) or not rel:
        return False
    try:
        parts = safe_name(rel)
    except ValueError:
        return False
    p = folder.joinpath(*parts)
    low = "/".join(parts).lower()
    if p.suffix.lower() not in (".exe", ".msi") or not p.is_file() or not p.resolve().is_relative_to(folder.resolve()):
        return False
    if low.startswith("prefix/") and (not low.startswith("prefix/pfx/drive_c/") or low.startswith("prefix/pfx/drive_c/windows/") or p.name.lower() == "steam.exe"):
        return False
    return True


def win_to_host(drive_c, winpath):
    winpath = (winpath or "").strip().strip('"')
    winpath = re.sub(r",\s*-?\d+$", "", winpath).strip('"')
    m = re.match(r"^[cC]:\\(.*)$", winpath)
    if not m:
        return None
    p = _ci_child(drive_c, m[1])
    if p is None:
        return None
    try:
        if not p.resolve().is_relative_to(Path(drive_c).resolve()):
            return None
    except OSError:
        return None
    return p


def parse_uninstall(reg):
    """Записи HKLM/HKCU …\\CurrentVersion\\Uninstall\\* з system.reg/user.reg Wine."""
    out = []
    try:
        text = Path(reg).read_text("utf-8", "replace")
    except OSError:
        return out
    cur = None
    for line in text.splitlines():
        if line.startswith("["):
            cur = None
            if re.search(r"\\\\CurrentVersion\\\\Uninstall\\\\[^\]]+\]", line, re.I):
                cur = {}
                out.append(cur)
        elif cur is not None and line.startswith('"'):
            m = re.match(r'"((?:[^"\\]|\\.)*)"="((?:[^"\\]|\\.)*)"\s*$', line)
            if m:
                cur[m[1]] = re.sub(r"\\(.)", r"\1", m[2])
    return out


def _lnk_targets(path):
    try:
        data = Path(path).read_bytes()[:MIB]
    except OSError:
        return []
    found = re.findall(rb"[A-Za-z]:\\[^\x00-\x1f\"*<>?|]{1,240}?\.exe", data, re.I)
    found = [x.decode("latin-1") for x in found]
    try:
        text = data.decode("utf-16-le", "ignore")
        found += re.findall(r"[A-Za-z]:\\[^\x00-\x1f\"*<>?|]{1,240}?\.exe", text, re.I)
    except Exception:
        pass
    return found


def _largest_exe(d):
    best = []
    for p in Path(d).rglob("*.exe"):
        try:
            if p.is_symlink() or not p.is_file() or JUNK.search(p.name):
                continue
            best.append((p.stat().st_size, p))
        except OSError:
            pass
    best.sort(key=lambda x: -x[0])
    return [p for _, p in best]


def find_installed(folder, key=""):
    """Справжній EXE після встановлення: Uninstall у реєстрі, .lnk, найбільший EXE у C:\\Games\\<key>."""
    folder = Path(folder)
    pfx = folder/"prefix/pfx"
    dc = pfx/"drive_c"
    if not dc.is_dir():
        return []
    cands = []

    def add(p):
        if p is None:
            return
        try:
            rel = str(p.relative_to(folder)).replace("\\", "/")
        except ValueError:
            return
        inner = rel[len("prefix/pfx/drive_c/"):] if rel.startswith("prefix/pfx/drive_c/") else ""
        if not inner or inner.lower().startswith(("windows/", "programdata/", "users/")) or JUNK.search(p.name):
            return
        top = inner.split("/")
        if top[0].lower().startswith("program files") and len(top) > 1 and _is_system("/".join(top[1:])):
            return
        if valid_exe(folder, rel) and rel not in cands:
            cands.append(rel)

    for reg in (pfx/"system.reg", pfx/"user.reg"):
        for entry in parse_uninstall(reg):
            if "wine" in (entry.get("Publisher", "")+" "+entry.get("DisplayName", "")).lower():
                continue
            icon = win_to_host(dc, entry.get("DisplayIcon", ""))
            if icon is not None and icon.suffix.lower() == ".exe":
                add(icon)
            loc = win_to_host(dc, entry.get("InstallLocation", ""))
            if loc is not None and loc.is_dir() and loc.resolve() != dc.resolve():
                for p in _largest_exe(loc)[:3]:
                    add(p)
    menus = [dc/"ProgramData/Microsoft/Windows/Start Menu/Programs", dc/"users/Public/Desktop"]
    users = dc/"users"
    if users.is_dir():
        for u in users.iterdir():
            menus += [u/"Desktop", u/"AppData/Roaming/Microsoft/Windows/Start Menu/Programs"]
    for m in menus:
        if m.is_dir() and not m.is_symlink():
            for lnk in m.rglob("*.lnk"):
                for target in _lnk_targets(lnk):
                    add(win_to_host(dc, target))
    for d in ([dc/"Games"/key] if key else []) + [dc/"Games", dc/"GOG Games", dc/"Program Files", dc/"Program Files (x86)"]:
        if d.is_dir() and not d.is_symlink():
            for p in _largest_exe(d)[:3]:
                add(p)
    return cands


def migrate_row(row, folder):
    """Записи 0.8: exe = інсталятор без встановленої гри → needs_install. Повертає True, якщо змінено."""
    if row.get("state"):
        return False
    folder = Path(folder)
    exe = row.get("exe") or ""
    if exe and valid_exe(folder, exe) and is_installer(folder/exe):
        row["installer"] = exe
        row["tech"] = exe_tech(folder/exe) or "unknown"
        found = find_installed(folder, row.get("key", ""))
        if found:
            row["exe"], row["state"], row["candidates"] = found[0], "ready", found[:8]
            row["artRevision"] = 0
        else:
            row["exe"], row["state"] = "", "needs_install"
        return True
    if exe and valid_exe(folder, exe):
        row["state"] = "ready"
        return True
    info = classify(folder, row.get("archive", ""))
    row["format"] = info["kind"]
    if info["kind"] == "installer":
        found = find_installed(folder, row.get("key", ""))
        row["installer"], row["tech"] = info["installer"], info["tech"]
        if found:
            row["exe"], row["state"], row["candidates"] = found[0], "ready", found[:8]
        else:
            row["exe"], row["state"] = "", "needs_install"
    elif info["kind"] == "game":
        row["exe"], row["state"] = info["exe"], "ready"
    else:
        row["state"] = "needs_exe"
    return True


# ---------------------------------------------------------------- параметри запуску

BLOCKED_ENV = {"LD_PRELOAD", "LD_LIBRARY_PATH", "PATH", "HOME", "USER", "PYTHONPATH", "PYTHONHOME", "STEAM_COMPAT_DATA_PATH", "STEAM_COMPAT_CLIENT_INSTALL_PATH", "STEAM_COMPAT_INSTALL_PATH", "WINEPREFIX"}


def parse_env(text):
    """«PROTON_USE_WINED3D=1 WINE_CPU_TOPOLOGY=2:0,1» → dict з перевіркою імен."""
    if isinstance(text, dict):
        items = list(text.items())
    else:
        items = []
        for tok in shlex.split(text or ""):
            if "=" not in tok:
                raise ValueError(f"Змінна без «=»: {tok}")
            items.append(tuple(tok.split("=", 1)))
    out = {}
    for k, v in items:
        k, v = str(k).strip(), str(v)
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", k) or k in BLOCKED_ENV or k.startswith("LD_"):
            raise ValueError(f"Цю змінну не можна задати: {k}")
        if "\0" in v or len(v) > 500:
            raise ValueError(f"Некоректне значення {k}")
        out[k] = v
    if len(out) > 24:
        raise ValueError("Забагато змінних")
    return out


def parse_args(text):
    text = text or ""
    if len(text) > 500 or "\0" in text:
        raise ValueError("Задовгі аргументи")
    return shlex.split(text)


def launch_plan(db, k, folder, available, base_env=None):
    """Команда запуску (для скрипта oldgames-run.py): гра або інсталятор у префіксі Proton."""
    row = db["games"][k]
    mode = "installer" if row.get("state") == "needs_install" or not row.get("exe") else "game"
    rel = row.get("exe") if mode == "game" else row.get("installer")
    if not rel or not valid_exe(folder, rel):
        raise ValueError("EXE не знайдено")
    target = Path(folder).joinpath(*safe_name(rel))
    name, proton, fallback = pick_proton(row.get("version"), db.get("default"), available)
    env = dict(STEAM_COMPAT_DATA_PATH=str(Path(folder)/"prefix"), STEAM_COMPAT_CLIENT_INSTALL_PATH=str(STEAM), STEAM_COMPAT_INSTALL_PATH=str(target.parent))
    base = base_env if base_env is not None else os.environ
    appid = row.get("appid")
    if appid:
        # protonfixes читає SteamAppId/SteamGameId; уже задані Steam значення не перезаписуємо (gamescope)
        if base.get("SteamAppId", "0") in ("", "0"):
            env["SteamAppId"] = str(appid)
        if not base.get("SteamGameId"):
            env["SteamGameId"] = str(appid)
        env["STEAM_COMPAT_APP_ID"] = "0"
    args = []
    if mode == "game":
        launch = row.get("launch") or {}
        env.update(parse_env(launch.get("env") or {}))
        args = parse_args(launch.get("args", ""))
    argv = [str(proton), "waitforexitandrun", str(target), *args]
    return dict(mode=mode, argv=argv, env=env, cwd=str(target.parent), proton=name, fallback=fallback, target=str(target))


def run_main(argv):
    """Точка входу скрипта ~/Games/OldGames/oldgames-run.py (самодостатня копія main.py)."""
    if argv and argv[0] == "run":
        argv = argv[1:]
    if not argv:
        print("usage: oldgames-run.py run <key>")
        return 2
    safe()
    k = check_key(argv[0])
    db = json.loads(DB.read_text())
    row = db["games"][k]
    folder = game_dir(row, k)
    try:
        plan = launch_plan(db, k, folder, tools())
    except ValueError as e:
        print("OldGames: помилка запуску:", e, flush=True)
        return 1
    if plan["fallback"]:
        print(f"OldGames: вибраний Proton недоступний, використовую {plan['proton']}", flush=True)
    (folder/"prefix").mkdir(exist_ok=True)
    os.chdir(plan["cwd"])
    os.environ.update(plan["env"])
    print("OldGames", VERSION, plan["mode"], plan["proton"], Path(plan["target"]).name, flush=True)
    if plan["mode"] == "game":
        os.execv(plan["argv"][0], plan["argv"])
    code = subprocess.call(plan["argv"])
    ws = wineserver(plan["argv"][0])
    if ws:
        subprocess.call([str(ws), "-w"], env=dict(os.environ, WINEPREFIX=str(folder/"prefix/pfx")))
    try:
        (ROOT/f".detect-{k}").write_text(str(int(time.time())))
    except OSError:
        pass
    return code


def play_script(k):
    return "#!/bin/sh\nexec /usr/bin/python3 -I "+shlex.quote(str(RUNNER))+" run "+shlex.quote(k)+" >> "+shlex.quote(str(ROOT/"launch.log"))+" 2>&1\n"


def session_env():
    """DISPLAY/XDG_RUNTIME_DIR тощо з процесу Steam (служба Decky їх не має)."""
    out = {}
    uid = os.getuid() if hasattr(os, "getuid") else 1000
    for p in Path("/proc").glob("[0-9]*"):
        try:
            if (p/"comm").read_text().strip() != "steam" or p.stat().st_uid != uid:
                continue
            env = dict(x.split("=", 1) for x in (p/"environ").read_bytes().decode("utf8", "replace").split("\0") if "=" in x)
        except OSError:
            continue
        if "pressure-vessel" in env.get("XAUTHORITY", "")+env.get("DBUS_SESSION_BUS_ADDRESS", ""):
            continue
        for k in ("DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "XDG_SESSION_TYPE"):
            if k in env:
                out[k] = env[k]
        if "DISPLAY" in out:
            break
    out.setdefault("DISPLAY", ":0")
    out.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
    return out


def game_running(folder):
    folder = str(Path(folder).resolve())
    for p in Path("/proc").glob("[0-9]*"):
        try:
            for link in ("cwd", "exe"):
                try:
                    t = os.readlink(p/link)
                except OSError:
                    continue
                if t == folder or t.startswith(folder+"/"):
                    return True
            cmd = (p/"cmdline").read_bytes()
            if (folder+"/").encode() in cmd:
                return True
        except OSError:
            continue
    return False


SAVE_DIRS = ["Documents", "Saved Games", "AppData/Roaming", "AppData/Local", "AppData/LocalLow"]


def save_sources(folder):
    folder = Path(folder)
    out = []
    users = folder/"prefix/pfx/drive_c/users"
    if users.is_dir():
        for u in users.iterdir():
            if u.is_symlink() or not u.is_dir() or u.name.lower() == "public":
                continue
            for sub in SAVE_DIRS:
                d = u/sub
                if d.is_dir() and not d.is_symlink():
                    for p in d.rglob("*"):
                        if p.is_symlink() or not p.is_file():
                            continue
                        rel = p.relative_to(d).parts
                        if rel and rel[0] in ("Microsoft", "Temp", "openxr", "vrclient"):
                            continue
                        out.append(p)
    for p in _walk_outside_prefix(folder) if folder.is_dir() else []:
        ext = p.suffix.lower()
        in_save_dir = any(re.fullmatch(r"saves?|save ?games?|saved ?games|profiles?", x, re.I) for x in p.relative_to(folder).parts[:-1])
        if (ext in (".sav", ".save", ".sv") or (re.search(r"save", p.stem, re.I) and ext in (".dat", ".bin", "")) or in_save_dir) and p.stat().st_size < 200*MIB:
            out.append(p)
    return out


def backup_saves(folder, k):
    files_ = save_sources(folder)
    if not files_:
        return ""
    target = plugin_path("saves")/f"{k}-{datetime.now():%Y%m%d-%H%M%S}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files_:
            z.write(p, str(p.relative_to(folder)).replace("\\", "/"))
    return str(target)


def removal_plan(row, k):
    """Що видалить uninstall: лише створене плагіном."""
    items = []
    appid = row.get("appid")

    def add(label, path, kind="file"):
        path = Path(path)
        if path.is_symlink() or not path.exists():
            return
        size = dir_size(path) if path.is_dir() else path.stat().st_size
        items.append(dict(label=label, path=str(path), size=size, kind=kind))
    try:
        add("Тека гри: файли, префікс Proton, архів/ISO, фікси", game_dir(row, k), "game")
    except ValueError:
        pass
    add("Скрипт запуску", ROOT/f"play-{k}")
    add("Значок ярлика", ROOT/f"{k}-icon.png")
    add("Маркер пошуку гри", ROOT/f".detect-{k}")
    if appid and str(appid).isdigit():
        for grid in (STEAM/"userdata").glob("*/config/grid"):
            for suf in ("p.png", ".png", "_hero.png", "_logo.png", ".json", "p.jpg", ".jpg", "_hero.jpg", "_logo.jpg"):
                add("Обкладинка Steam", grid/f"{appid}{suf}")
        add("Кеш шейдерів", STEAM/"steamapps/shadercache"/str(appid), "dir")
        add("Префікс Steam (compatdata ярлика)", STEAM/"steamapps/compatdata"/str(appid), "dir")
    return items


# ---------------------------------------------------------------- плагін

class Plugin:
    async def _main(self):
        self.items = {}
        self.meta = {}
        self.artcache = {}
        self.downloads = {}
        self.job = None
        self.task = None
        self.cache = {}
        self.steam_wait = {}
        self.preview = None
        self.preview_result = None
        self.db = json.loads(DB.read_text()) if DB.exists() else {"default": "", "games": {}}
        self.db.setdefault("games", {})
        self.db.setdefault("default", "")
        try:
            await asyncio.to_thread(self._startup)
        except Exception as e:
            log.error("OldGames startup: %r", e)
        log.info("OldGames %s: %d ігор, MEGA: %s", VERSION, len(self.db["games"]), bool(mega_tool()))
        self.preview = asyncio.create_task(self._preview())

    def _startup(self):
        safe()
        ROOT.mkdir(parents=True, exist_ok=True)
        # самодостатній скрипт запуску: копія main.py поза текою плагіна
        me = Path(__file__).read_bytes()
        if not RUNNER.exists() or RUNNER.read_bytes() != me:
            tmp = RUNNER.with_suffix(".tmp")
            tmp.write_bytes(me)
            tmp.replace(RUNNER)
        try:
            if migrate_legacy_tools():
                log.info("OldGames: tools перенесено в %s", plugin_path("tools"))
        except OSError as e:
            log.warning("OldGames tools migrate: %r", e)
        changed = False
        for k, row in list(self.db["games"].items()):
            try:
                check_key(k)
                folder = game_dir(row, k)
            except ValueError:
                continue
            try:
                if migrate_row(row, folder):
                    changed = True
                    log.info("OldGames migrate %s → %s", k, row.get("state"))
            except Exception as e:
                log.warning("OldGames migrate %s: %r", k, e)
            script = ROOT/f"play-{k}"
            if script.exists() and script.read_text() != play_script(k):
                script.write_text(play_script(k))
                script.chmod(0o700)
        if changed:
            self.save()
        # тимчасові теки після збою (старші за годину)
        for root in drives().values():
            try:
                for p in Path(root).glob("tmp*"):
                    if p.is_dir() and not p.is_symlink() and time.time()-p.stat().st_mtime > 3600:
                        shutil.rmtree(p, ignore_errors=True)
            except OSError:
                pass

    async def _preview(self, delays=(5, 15, 30, 60, 120, 300)):
        """Каталог на старті; без мережі (після перезавантаження консолі) — повтори з наростаючою паузою."""
        attempt = 0
        while True:
            try:
                result = await self._browse("", 1)
                log.info("OldGames catalog ready: %d cards", len(result["rows"]))
                self.preview_result = result
                await emit("og_catalog")
                return result
            except asyncio.CancelledError:
                raise
            except Exception as e:
                pause = delays[min(attempt, len(delays)-1)]
                attempt += 1
                log.warning("OldGames catalog error (спроба %d, наступна через %d с): %s", attempt, pause, e)
                await asyncio.sleep(pause)

    def save(self):
        safe()
        ROOT.mkdir(parents=True, exist_ok=True)
        tmp = DB.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.db))
        tmp.replace(DB)

    async def _cached(self, name, ttl, fn):
        hit = self.cache.get(name)
        if hit and time.monotonic()-hit[0] < ttl:
            return hit[1]
        value = await asyncio.to_thread(fn)
        self.cache[name] = (time.monotonic(), value)
        return value

    def _row(self, k):
        row = self.db["games"].get(k)
        if not row:
            raise ValueError("Гру не знайдено. Оновіть список.")
        return row

    async def state(self):
        st = await self._cached("storage", 10, storage)
        tl = await self._cached("tools", 10, lambda: list(tools()))
        lc = await self._cached("local", 10, lambda: list(local()))
        mg = await self._cached("mega", 60, lambda: bool(mega_tool()))
        await self._cached("markers", 10, self._markers)
        return dict(**self.db, storage=st, tools=tl, local=lc, mega=mg, version=VERSION,
                    task=self.task.snapshot() if self.task else None, busy=bool(self.job))

    def _markers(self):
        """Після ручного встановлення скрипт запуску лишає .detect-<key> → шукаємо EXE."""
        changed = False
        for m in ROOT.glob(".detect-*"):
            k = m.name[len(".detect-"):]
            row = self.db["games"].get(k)
            m.unlink(missing_ok=True)
            if not row or row.get("state") != "needs_install":
                continue
            try:
                found = find_installed(game_dir(row, k), k)
            except ValueError:
                continue
            if found:
                row.update(exe=found[0], state="ready", candidates=found[:8], artRevision=0)
                changed = True
                log.info("OldGames detect %s → %s", k, found[0])
        if changed:
            self.save()
        return changed

    async def favorite(self, key):
        row = self.items.get(key) or self.db['games'].get(key)
        fav = self.db.setdefault("favorites", {})
        if key in fav:
            del fav[key]
        elif row:
            fav[key] = dict(row, zip=bool(self.downloads.get(key, ([],))[0]))
        self.save()

    async def search(self, q, n, order="popular"):
        if not q and order == "popular" and int(n) == 1:
            if self.preview_result and self.preview_result["rows"]:
                result, self.preview_result = self.preview_result, None
                return result
            if self.preview is not None and not self.preview.done():
                # фоновий каталог ще вантажиться: коротко чекаємо, але не блокуємо UI на хвилини повторів
                await asyncio.wait({self.preview}, timeout=8)
                if self.preview_result and self.preview_result["rows"]:
                    result, self.preview_result = self.preview_result, None
                    return result
        return await self._browse(q, n, order)

    async def check_update(self, force=False):
        """Остання версія з GitHub Releases; кеш 10 хв."""
        hit = self.cache.get("update")
        if hit and not force and time.monotonic()-hit[0] < 600:
            return hit[1]
        try:
            result = await asyncio.to_thread(check_release, VERSION)
        except Exception as e:
            raise ValueError(update_error(e))
        self.cache["update"] = (time.monotonic(), result)
        log.info("OldGames update: %s → %s (newer=%s)", result["current"], result["latest"], result["newer"])
        return result

    async def _browse(self, q, n, order="popular"):
        n = max(1, int(n))
        url = SITE+("" if q else "games/")+(f"page/{n}/" if n > 1 else "")+("?s="+quote(q) if q else "")
        if not q and order in ("az", "newest", "oldest", "random"):
            url += "?sort="+order
        html = await asyncio.to_thread(page, url)
        rows = catalog(html)
        more = bool(re.search(r'class="next page-numbers"|href="[^"]*/page/'+str(n+1)+r'/', html))
        if not rows and not q:
            raise ValueError("Не вдалося прочитати каталог. Повторіть запит.")
        gate = asyncio.Semaphore(3)

        async def inspect(row):
            key = row["key"]
            if key not in self.downloads:
                async with gate:
                    body = await asyncio.to_thread(page, SITE+"game/"+key+"/")
                links = re.findall(r'game-file-link" href="https://oldgamesdownload.com/file/([a-f0-9-]+)/".*?game-file-name">([^<]+)', body, re.S)
                self.meta[key] = metadata(body)
                self.downloads[key] = (files(body), [[uid, unescape(name)] for uid, name in links])
            win, links = self.downloads[key]
            if not links:
                return None
            row.update(self.meta.get(key, {}))
            self.items[key] = row
            return dict(**row, zip=bool(win))
        result = await asyncio.gather(*(inspect(r) for r in rows), return_exceptions=True)
        errors = sum(isinstance(r, Exception) for r in result)
        if rows and errors == len(rows):
            raise ValueError("Сайт не відповідає. Спробуйте ще раз.")
        return dict(rows=[r for r in result if isinstance(r, dict)], more=more, errors=errors)

    async def options(self, k):
        if k not in self.downloads:
            row = self.items.get(k) or self.db.get("favorites", {}).get(k)
            if not row:
                raise ValueError("Повторіть пошук гри")
            body = await asyncio.to_thread(page, SITE+"game/"+k+"/")
            links = re.findall(r'game-file-link" href="https://oldgamesdownload.com/file/([a-f0-9-]+)/".*?game-file-name">([^<]+)', body, re.S)
            self.downloads[k] = (files(body), [[uid, unescape(name)] for uid, name in links])
            self.items[k] = row
        win, links = self.downloads[k]
        return dict(win=win, other=[v for v in links if v not in win])

    async def mirrors(self, uid):
        return await asyncio.to_thread(sources, uid)

    async def _unload(self):
        if self.preview is not None and not self.preview.done():
            self.preview.cancel()
        if self.job:
            if self.task:
                self.task.stop.set()
            try:
                await asyncio.wait_for(asyncio.shield(self.job), 5)
            except Exception:
                pass

    async def cancel(self):
        if self.job and self.task:
            self.task.stop.set()
            self.task.set(status="Скасування…")

    # ------------------------------------------------------------ задачі

    async def _ticker(self, task):
        last = -1
        while True:
            if task.rev != last:
                last = task.rev
                await emit("og_task", task.snapshot())
            if task.finished:
                break
            await asyncio.sleep(.5)

    def _start(self, task, fn, *args):
        self.task = task
        self.job = asyncio.create_task(self._run(task, fn, args))

    async def _run(self, task, fn, args):
        ticker = asyncio.create_task(self._ticker(task))
        try:
            row = await asyncio.to_thread(fn, task, *args)
            self.db["games"][task.key] = row
            self.save()
            await emit("og_state")
            if row.get("state") == "ready":
                task.begin("steam", "Додаю гру в Steam…")
                ev = self.steam_wait[task.id] = asyncio.Event()
                try:
                    await asyncio.wait_for(ev.wait(), 90)
                except asyncio.TimeoutError:
                    task.warning = task.warning or "Ярлик Steam буде створено під час наступного запуску OldGames"
                finally:
                    self.steam_wait.pop(task.id, None)
                task.finish(warning=task.warning, status=task.warning or "Готово. Гру додано в Steam і колекцію OldGames.")
            else:
                task.drop("steam")
                task.finish(warning=task.warning or "Потрібне встановлення гри", status=task.warning or "Завантажено. Потрібне встановлення гри.")
            log.info("OldGames task %s: %s", task.key, task.status)
        except Exception as e:
            msg = "Архів пошкоджений. Спробуйте інше джерело." if isinstance(e, zipfile.BadZipFile) else (str(e) or type(e).__name__)
            task.finish(error=msg)
            log.warning("OldGames task %s: %s", task.key, msg)
        finally:
            self.job = None
            await asyncio.sleep(0)
            try:
                await asyncio.wait_for(ticker, 2)
            except Exception:
                ticker.cancel()
            await emit("og_state")

    async def steam_done(self, task_id):
        ev = self.steam_wait.get(task_id)
        if ev:
            ev.set()
        return bool(ev)

    async def install(self, k, uid, filename, preferred, disk):
        safe()
        check_key(k)
        if self.job:
            raise ValueError("Триває інше завантаження")
        if k in self.db["games"]:
            raise ValueError("Гру вже встановлено")
        src = self.items.get(k) or self.db.get("favorites", {}).get(k)
        if not src:
            raise ValueError("Повторіть пошук гри")
        root = drive(disk)
        if space(root) < GIB:
            raise ValueError("Замало місця на диску")
        if (root/k).exists():
            raise ValueError("Папка гри вже існує")
        if filename:
            archive = local().get(filename)
            info = zip_inspect(archive, src.get("title", "")) if archive else None
            if not info or not info["ok"]:
                raise ValueError("Цей архів не схожий на гру" + (f": {info['reason']}" if info else ""))
        row = {x: y for x, y in src.items() if x != "zip"}
        row["disk"] = disk
        self.db["disk"] = disk
        self.save()
        task = Task(k, row.get("title", k), ORDER if not filename else ORDER[1:])
        task.set(status="Підготовка…")
        self._start(task, self.prepare, row, uid, filename, preferred)

    def prepare(self, task, row, uid, filename, preferred):
        k = row["key"]
        root = drive(row["disk"])
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as temp:
            t = Path(temp)
            if filename:
                src = local()[filename]
                row["archive"] = filename
            else:
                task.begin("download", "Підключення…")
                names = dict(files(page(SITE+"game/"+k+"/")))
                if uid not in names and len(names) == 1:
                    uid = next(iter(names))           # 0.9.1: єдиний файл гри — беремо його (UI міг не встигнути вибрати)
                if uid not in names:
                    raise ValueError("Файл недоступний" if not names else "Виберіть файл гри у картці (їх кілька)")
                row["archive"] = names[uid]
                src = t/"download.zip"
                download(uid, src, task, preferred, parse_size(row.get("size")))
            task.begin("unpack", "Розпакування й перевірка ZIP…")
            folder = t/"game"
            folder.mkdir()
            unpack(src, folder, task)
            guard(task, t)
            if (root/k).exists():
                raise ValueError("Папка вже існує")
            folder.rename(root/k)
        row.update(version=row.get("version", ""), exe="")
        return self._setup(task, row, root/k)

    def _setup(self, task, row, folder):
        """Класифікація → (тихе встановлення) → пошук EXE."""
        info = classify(folder, row.get("archive", ""))
        row["format"] = info["kind"]
        log.info("OldGames classify %s: %s %s %s", row["key"], info["kind"], info.get("tech"), info.get("installer") or info.get("exe"))
        if info["kind"] == "game":
            task.drop("install")
            task.begin("detect", "Пошук файлу запуску…")
            row.update(exe=info["exe"], state="ready")
            return row
        if info["kind"] != "installer":
            task.drop("install")
            row.update(state="needs_exe")
            task.warning = "Не вдалося визначити файл запуску — виберіть EXE у картці гри"
            return row
        row.update(installer=info["installer"], tech=info["tech"], exe="", state="needs_install")
        if not silent_capable(info["tech"]):
            task.drop("install")
            task.warning = f"{TECH_NAMES.get(info['tech'], info['tech'])}: потрібне ручне встановлення (кнопка «Встановити вручну»)"
            return row
        return self._install(task, row, folder)

    def _install(self, task, row, folder):
        k = row["key"]
        task.begin("install", f"Встановлення ({TECH_NAMES.get(row.get('tech'), '')})…")
        try:
            self._silent_install(task, row, folder)
        except Stop:
            raise
        except Exception as e:
            log.warning("OldGames silent install %s: %r", k, e)
            task.warning = f"Тихе встановлення не вдалося ({e}). Спробуйте «Встановити вручну»."
        task.begin("detect", "Пошук встановленої гри…")
        found = find_installed(folder, k)
        if found:
            row.update(exe=found[0], state="ready", candidates=found[:8], artRevision=0)
            task.warning = None
        elif not task.warning:
            task.warning = "Інсталятор завершився, але гру не знайдено. Спробуйте «Встановити вручну»."
        return row

    def _silent_install(self, task, row, folder):
        k = row["key"]
        installer = Path(folder).joinpath(*safe_name(row["installer"]))
        if not valid_exe(folder, row["installer"]):
            raise ValueError("інсталятор не знайдено")
        name, proton, fallback = pick_proton(row.get("version"), self.db.get("default"), tools())
        prefix = Path(folder)/"prefix"
        prefix.mkdir(exist_ok=True)
        pfx = prefix/"pfx"
        cmd = [str(proton), "waitforexitandrun", *installer_command(row["tech"], installer, k, pfx/"drive_c")]
        env = clean_env()
        env.update(session_env())
        env.update(STEAM_COMPAT_DATA_PATH=str(prefix), STEAM_COMPAT_CLIENT_INSTALL_PATH=str(STEAM), STEAM_COMPAT_INSTALL_PATH=str(installer.parent), STEAM_COMPAT_APP_ID="0", SteamAppId="0")
        estimate = max(int(dir_size(installer.parent)*1.5), 50*MIB)
        watch = lambda: sum(dir_size(d) for d in [pfx/"drive_c/Games"] + [pfx/"drive_c"/n/c.name for n in ("Program Files", "Program Files (x86)") if (pfx/"drive_c"/n).is_dir() for c in (pfx/"drive_c"/n).iterdir() if c.name.lower() not in SYSTEM_DIRS and not c.name.lower().startswith("windows")] if d.is_dir())
        baseline = watch() if pfx.is_dir() else 0
        plugin_path("logs").mkdir(parents=True, exist_ok=True)
        log.info("OldGames install %s via %s%s: %s", k, name, " (запасний)" if fallback else "", " ".join(cmd[2:]))
        with open(plugin_path("logs", f"{k}-install.log"), "ab") as out:
            proc = subprocess.Popen(cmd, cwd=str(installer.parent), env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
            start = last = time.monotonic()
            prev = -1
            try:
                while proc.poll() is None:
                    if task.stop.is_set():
                        raise Stop("Скасовано")
                    size = max(0, watch()-baseline) if pfx.is_dir() else 0
                    now = time.monotonic()
                    if size != prev:
                        prev, last = size, now
                    if now-start > 3600:
                        raise ValueError("встановлення триває понад 60 хв")
                    if now-last > 600:
                        raise ValueError("10 хв без нових файлів")
                    task.set(pct=min(.99, size/estimate), status=("Підготовка префікса Proton…" if not size else f"Встановлення · {size/MIB:.0f} МіБ"), bytes=size, total=estimate)
                    task.stop.wait(2)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    ws = wineserver(proton)
                    if ws:
                        subprocess.call([str(ws), "-k"], env=dict(env, WINEPREFIX=str(pfx)), timeout=30)
            ws = wineserver(proton)
            if ws:
                try:
                    subprocess.call([str(ws), "-w"], env=dict(env, WINEPREFIX=str(pfx)), timeout=300)
                except subprocess.TimeoutExpired:
                    subprocess.call([str(ws), "-k"], env=dict(env, WINEPREFIX=str(pfx)), timeout=30)
        if proc.returncode:
            raise ValueError(f"код виходу {proc.returncode}")

    async def install_game(self, k, mode="auto"):
        """needs_install → тиха установка в задачі або ручний режим (вікно інсталятора через ярлик Steam)."""
        safe()
        row = self._row(k)
        if self.job:
            raise ValueError("Триває інша задача")
        if row.get("state") != "needs_install" or not row.get("installer"):
            raise ValueError("Гра не потребує встановлення")
        folder = game_dir(row, k)
        if mode == "manual" or not silent_capable(row.get("tech", "")):
            info = await self.shortcut_info(k)
            return dict(info, manual=True)
        task = Task(k, row.get("title", k), ["install", "detect", "steam"])
        self._start(task, lambda t, r, f: self._install(t, dict(r), f), row, folder)
        return dict(manual=False)

    async def detect(self, k):
        row = self._row(k)
        folder = game_dir(row, k)
        found = await asyncio.to_thread(find_installed, folder, k)
        if not found:
            raise ValueError("Встановлену гру не знайдено. Завершіть встановлення або виберіть EXE вручну.")
        row.update(exe=found[0], state="ready", candidates=found[:8], artRevision=0)
        self.save()
        await emit("og_state")
        return found

    async def classify(self, k):
        row = self._row(k)
        return await asyncio.to_thread(classify, game_dir(row, k), row.get("archive", ""))

    async def local_archives(self, k):
        """ZIP з ~/Downloads для імпорту: лише схожі на гру; підходящі до назви — першими."""
        title = (self.items.get(k) or self.db.get("favorites", {}).get(k) or {}).get("title", "")

        def scan():
            found = [zip_inspect(p, title) for p in local().values()]
            ok = sorted((x for x in found if x["ok"]), key=lambda x: (not x["match"], x["name"].lower()))
            return dict(items=ok, hidden=len(found)-len(ok))
        return await asyncio.to_thread(scan)

    async def programs_info(self, k):
        """EXE для вибору файлу запуску: ім'я, тека, розмір, чи інсталятор."""
        row = self._row(k)
        folder = game_dir(row, k)
        rels = await self.programs(k)

        def info():
            out = []
            for rel in rels:
                p = folder.joinpath(*safe_name(rel))
                try:
                    size = p.stat().st_size
                except OSError:
                    continue
                out.append(dict(path=rel, name=p.name, dir=rel.rsplit("/", 1)[0] if "/" in rel else "", size=size,
                                installer=bool(INSTALLER_NAME.match(p.name)) and not UNINSTALLER.match(p.name), uninstaller=bool(UNINSTALLER.match(p.name))))
            out.sort(key=lambda x: (x["uninstaller"], x["installer"], x["path"] != row.get("exe"), -x["size"]))
            return out
        return await asyncio.to_thread(info)

    async def set_exe(self, k, exe):
        row = self._row(k)
        folder = game_dir(row, k)
        if not valid_exe(folder, exe):
            raise ValueError("EXE не знайдено")
        if is_installer(folder.joinpath(*safe_name(exe))):
            raise ValueError("Це інсталятор, а не гра. Використайте «Встановити гру».")
        row.update(exe=exe, state="ready", artRevision=0)
        self.save()
        await emit("og_state")
        return exe

    async def set_disk(self, disk):
        drive(disk)
        self.db["disk"] = disk
        self.save()
        return disk

    async def programs(self, k):
        row = self._row(k)
        folder = game_dir(row, k)
        out = await asyncio.to_thread(list_programs, folder)
        for x in row.get("candidates", []):
            if x not in out and valid_exe(folder, x):
                out.append(x)
        return out

    async def art(self, k):
        row = self.db["games"].get(k) or self.items.get(k) or self.db.get("favorites", {}).get(k)
        if k in self.artcache:
            return self.artcache[k]
        if not row:
            raise ValueError("Повторіть пошук гри")

        def norm(t):
            return " ".join(re.sub(r"[^\w ]", " ", unescape(t).lower().replace("&", " and ")).replace("_", " ").split())

        def get():
            title = norm(row["title"])
            result = {}
            try:
                query = " ".join(x for x in title.split() if x != "and")
                html = page("https://gamesdb.launchbox-app.com/games/results/"+quote(query))
                found = []
                for slug, body in re.findall(r'href="/games/details/([\w-]+)"(.{0,2400}?)</h3>\s*<p[^>]*>Windows</p>', html, re.S):
                    candidate = norm(body.split("<h3")[-1].partition(">")[2])
                    if candidate == title or (row.get("year") and candidate == title+" "+row["year"]):
                        found.append(slug)
                if len(set(found)) != 1:
                    return result
                slug = found[0]
                data = page("https://gamesdb.launchbox-app.com/games/images/"+slug)
                for url, desc in re.findall(r'href="(https://images.launchbox-app.com/[a-f0-9-]+\.(?:png|jpg|webp))"[^>]+?data-title="([^"]+)"', data):
                    for tag, key in (("Clear Logo", "logo"), ("Fanart - Background", "hero"), ("Banner", "banner"), ("Box - Front", "box")):
                        if (" - "+tag+" Image") in desc and "Fanart - Box" not in desc:
                            result.setdefault(key, url)
                log.info("OldGames artwork: %s %s", slug, sorted(result))
            except Exception as e:
                log.warning("OldGames art: %s", str(e)[:120])
            return result
        data = await asyncio.to_thread(get)
        data["cover"] = row.get("pic", "")
        self.artcache[k] = data
        return data

    async def image(self, url):
        if not re.fullmatch(r"https://(?:images\.launchbox-app\.com/[a-f0-9-]+|oldgamesdownload\.com/wp-content/uploads/[\w./-]+)\.(?:jpg|jpeg|webp|png)", url):
            raise ValueError("Невідоме зображення")
        cache = plugin_path("cache", "img")/(hashlib.sha1(url.encode()).hexdigest()+Path(urlsplit(url).path).suffix)

        def load():
            if cache.is_file():
                return base64.b64encode(cache.read_bytes()).decode()
            with fetch(url) as f:
                data = f.read(12000000)
            try:
                cache.parent.mkdir(parents=True, exist_ok=True)
                tmp = cache.with_suffix(".tmp")
                tmp.write_bytes(data)
                tmp.replace(cache)
            except OSError:
                pass
            return base64.b64encode(data).decode()
        return await asyncio.to_thread(load)

    async def gameicon(self, k):
        row = self._row(k)
        rel = row.get("exe") or row.get("installer") or ""
        try:
            folder = game_dir(row, k)
        except ValueError:
            return ""
        if rel and valid_exe(folder, rel):
            target = folder.joinpath(*safe_name(rel))
            try:
                res = await asyncio.to_thread(subprocess.run, ["/usr/bin/7z", "x", "-so", str(target), ".rsrc/0/ICON/1.ico"], capture_output=True, timeout=8, env=clean_env())
                if res.stdout[:4] == b"\x00\x00\x01\x00" and len(res.stdout) < 2000000:
                    return base64.b64encode(res.stdout).decode()
            except Exception:
                pass
        return ""

    async def decorated(self, k, id, icon):
        row = self._row(k)
        check_key(k)
        if row.get("appid") != id:
            raise ValueError("ID")
        ROOT.mkdir(parents=True, exist_ok=True)
        path = ROOT/(k+"-icon.png")
        path.write_bytes(base64.b64decode(icon, validate=True))
        return str(path)

    async def applied(self, k, id):
        row = self._row(k)
        if row.get("appid") == id:
            row["artwork"] = id
            row["artRevision"] = 2
            self.save()

    async def choose(self, k, version):
        if version and version not in tools():
            raise ValueError("Цю версію Proton не знайдено")
        if k:
            self._row(k)["version"] = version
        elif version:
            self.db["default"] = version
        else:
            raise ValueError("Виберіть Proton")
        self.save()
        self.cache.pop("tools", None)
        return version

    def _script(self, k):
        check_key(k)
        ROOT.mkdir(parents=True, exist_ok=True)
        if not RUNNER.exists():
            RUNNER.write_bytes(Path(__file__).read_bytes())
        script = ROOT/("play-"+k)
        script.write_text(play_script(k))
        script.chmod(0o700)
        return script

    async def shortcut_info(self, k):
        """Шлях для ярлика Steam без зміни exe (для sync)."""
        row = self._row(k)
        script = self._script(k)
        return dict(path=str(script), dir=str(ROOT), appid=row.get("appid", 0))

    async def launch(self, k, exe):
        safe()
        check_key(k)
        row = self._row(k)
        folder = game_dir(row, k)
        if exe:
            if exe not in await self.programs(k) and not valid_exe(folder, exe):
                raise ValueError("EXE не знайдено")
            if is_installer(folder.joinpath(*safe_name(exe))):
                # інсталятор не запам'ятовуємо як гру
                row.update(installer=exe, tech=exe_tech(folder.joinpath(*safe_name(exe))) or "unknown", state="needs_install", exe="")
            else:
                row.update(exe=exe, state="ready")
        available = tools()
        name, _, fallback = pick_proton(row.get("version"), self.db.get("default"), available)
        if not self.db.get("default"):
            self.db["default"] = name
        row["played"] = int(time.time())
        self.save()
        script = self._script(k)
        return dict(path=str(script), dir=str(ROOT), appid=row.get("appid", 0), proton=name, fallback=fallback, mode="installer" if row.get("state") == "needs_install" else "game")

    async def set_launch(self, k, env="", args=""):
        row = self._row(k)
        parsed = parse_env(env)
        parse_args(args)
        row["launch"] = dict(env=parsed, args=args or "")
        self.save()
        return row["launch"]

    async def shortcut(self, k, appid):
        if not 0 < int(appid) < 2**32:
            raise ValueError("Steam не створив ярлик")
        self._row(k)["appid"] = int(appid)
        self.save()

    async def collection(self, cid=""):
        """Запам'ятати id колекції Steam «OldGames» (створює фронтенд)."""
        if cid and not re.fullmatch(r"[\w*+=/-]{1,64}", cid):
            raise ValueError("ID колекції")
        self.db["collection"] = cid
        self.save()

    # ------------------------------------------------------------ видалення

    async def uninstall_plan(self, k):
        check_key(k)
        row = self._row(k)

        def build():
            items = removal_plan(row, k)
            running = False
            saves = []
            try:
                folder = game_dir(row, k)
                running = game_running(folder)
                saves = [str(p.relative_to(folder)).replace("\\", "/") for p in save_sources(folder)][:50]
            except ValueError:
                pass
            return dict(key=k, title=row.get("title", k), appid=row.get("appid", 0), items=items, total=sum(i["size"] for i in items),
                        running=running, saves=saves, busy=bool(self.job and self.task and self.task.key == k),
                        warning="Збереження ігор зазвичай лежать у префіксі Proton (drive_c/users/steamuser) або в теці гри — вони будуть видалені.")
        return await asyncio.to_thread(build)

    async def uninstall(self, k, keep_saves=False):
        safe()
        check_key(k)
        row = self._row(k)
        if self.job and self.task and self.task.key == k:
            raise ValueError("Спершу скасуйте задачу цієї гри")

        def work():
            folder = None
            try:
                folder = game_dir(row, k)
            except ValueError:
                d = Path(drive(row.get("disk", "internal")))/k
                if d.exists() or d.is_symlink():
                    raise  # тека існує, але не наша (симлінк, поза коренем) — нічого не чіпаємо
            if folder is not None and game_running(folder):
                raise ValueError("Гра ще запущена. Закрийте її й повторіть.")
            backup = backup_saves(folder, k) if (keep_saves and folder is not None) else ""
            plan = removal_plan(row, k)
            freed = sum(i["size"] for i in plan)
            for item in plan:
                p = Path(item["path"])
                if p.is_symlink():
                    continue
                if item["kind"] == "game":
                    shutil.rmtree(game_dir(row, k))
                elif item["kind"] == "dir":
                    if p.is_dir() and p.parent.name in ("shadercache", "compatdata") and p.name.isdigit():
                        shutil.rmtree(p)
                else:
                    p.unlink(missing_ok=True)
            for log_file in plugin_path("logs").glob(f"{k}-*.log"):
                log_file.unlink(missing_ok=True)
            return freed, backup
        try:
            freed, backup = await asyncio.to_thread(work)
        except ValueError:
            raise
        except Exception as e:
            row["state"] = "broken"
            self.save()
            log.warning("OldGames uninstall %s: %r", k, e)
            raise ValueError(f"Видалено не все ({e}). Натисніть «Видалити» ще раз.")
        self.db["games"].pop(k, None)
        self.db.get("favorites", {}).pop(k, None)
        self.artcache.pop(k, None)
        self.save()
        log.info("OldGames uninstalled %s, %.1f МіБ", k, freed/MIB)
        await emit("og_state")
        return dict(freed=freed, saves=backup)


if __name__ == "__main__":
    sys.exit(run_main(sys.argv[1:]))
