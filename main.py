import ssl, asyncio, json, os, re, shutil, shlex, signal, stat, subprocess, sys, tempfile, zipfile, tarfile, time, threading, logging, hashlib, base64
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
        return "0.10.0"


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


# Лише Windows: інші платформи сайту (DOS, Mac, консолі) не показуються й не завантажуються.
GAME_FILE_RE = re.compile(r"\.(zip|rar|7z|iso|exe|msi|cab)$|\.part\d+\.rar$|\.7z\.\d{3}$|\.r\d{2}$", re.I)
PLATFORM_WORD = re.compile(r"\b(windows|win32|pc)\b", re.I)


def _windows_sections(s):
    return re.findall(r'<section class="game-platform" data-platform="windows"[^>]*>(.*?)</section>', s, re.S)


def volume_part(name):
    """(основа набору, номер частини) для багатотомних архівів (.part1.rar, .7z.001, .r00), інакше None."""
    low = (name or "").lower()
    m = re.fullmatch(r"(.+)\.part0*(\d+)\.rar", low)
    if m:
        return m[1]+".rar", int(m[2])
    m = re.fullmatch(r"(.+\.7z)\.0*(\d+)", low)
    if m:
        return m[1], int(m[2])
    m = re.fullmatch(r"(.+)\.r(\d{2})", low)
    if m:
        return m[1]+".rar", int(m[2])+2
    return None


def group_volumes(items):
    """Частини одного архіву → один запис з parts; неповні набори — у broken (лише браузер)."""
    sets, singles = {}, []
    for it in items:
        v = volume_part(it["name"])
        if v:
            sets.setdefault(v[0], []).append((v[1], it))
        else:
            singles.append(it)
    win, broken = [], []
    for it in singles:
        low = it["name"].lower()
        if low in sets and low.endswith(".rar"):
            sets[low].append((1, it))  # схема .rar + .r00, .r01…: сам .rar — перша частина
        else:
            win.append(dict(it, display=it["name"], parts=[dict(uid=it["uid"], name=it["name"])]))
    for base, parts in sets.items():
        parts.sort(key=lambda x: x[0])
        if [n for n, _ in parts] != list(range(1, len(parts)+1)):
            broken += [[p["uid"], p["name"]] for _, p in parts]
            continue
        first = parts[0][1]
        win.append(dict(uid=first["uid"], name=first["name"], size=first.get("size", ""), display=f"{first['name']} ({len(parts)} частин)",
                        parts=[dict(uid=p["uid"], name=p["name"]) for _, p in parts]))
    return win, broken


def parse_page_files(s):
    """Сторінка гри → win (файли гри будь-якого підтримуваного формату), docs (посібники/readme Windows), other (інші Windows-файли)."""
    game, docs, other = [], [], []
    for body in _windows_sections(s):
        for cls, href, name, rest in re.findall(r'<li class="game-file (game-file-[\w-]+)">\s*<a class="game-file-link" href="([^"]+)"[^>]*>.*?game-file-name">([^<]+)</span>\s*</a>(.*?)</li>', body, re.S):
            name = unescape(name).strip()
            size = re.search(r'game-file-size">([^<]+)', rest)
            m = re.fullmatch(r"https://oldgamesdownload\.com/file/([a-f0-9-]{36})/", href)
            if cls == "game-file-file" and m and GAME_FILE_RE.search(name):
                game.append(dict(uid=m[1], name=name, size=size[1].strip() if size else ""))
            elif cls != "game-file-file" and re.fullmatch(r"https://oldgamesdownload\.com/[a-z]+/[\w%.-]+/", href):
                docs.append([href, name])
            elif m:
                other.append([m[1], name])
    extra = s.partition('game-platform-other')[2]
    extra = extra[:extra.find("</details>")] if "</details>" in extra else ""
    for href, name in re.findall(r'<a class="game-file-link" href="(https://oldgamesdownload\.com/manual/[\w%.-]+/)"[^>]*>.*?game-file-name">([^<]+)', extra, re.S):
        name = unescape(name).strip()
        if PLATFORM_WORD.search(name) and [href, name] not in docs:
            docs.append([href, name])
    win, broken = group_volumes(game)
    return dict(win=win, docs=docs, other=other+broken)


def files(s):
    return [[w["uid"], w["display"]] for w in parse_page_files(s)["win"]]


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
    u = urlsplit(asset["browser_download_url"])
    if u.scheme != "https" or u.hostname != "github.com" or not u.path.startswith(f"/{UPDATE_REPO}/releases/download/"):
        raise ValueError("Асет оновлення не з репозиторію OldGames")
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
    newer = is_newer(rel["latest"], current)
    blocked = "Реліз без SHA-256 — оновлення вимкнено з міркувань безпеки" if newer and not rel["sha256"] else ""
    return dict(rel, current=current, newer=newer and not blocked, blocked=blocked)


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


def no_symlinks(path, stop_at):
    """Жоден компонент шляху від path угору до stop_at (не включно) не є символьним посиланням."""
    path, stop_at = Path(path), Path(stop_at)
    cur = path
    while cur != stop_at and cur.parent != cur:
        try:
            if stat.S_ISLNK(os.lstat(cur).st_mode):
                raise ValueError(f"Шлях містить символьне посилання: {cur}")
        except FileNotFoundError:
            pass
        cur = cur.parent
    return path


def drive(key):
    root = drives().get(key or "internal")
    if not root:
        raise ValueError("Підключіть вибраний носій")
    no_symlinks(root, HOME if (key or "internal") == "internal" else Path(key))
    return root


def plugin_dir(*parts):
    """Тека всередині ROOT (saves, logs, cache…): без символьних посилань у шляху."""
    return no_symlinks(plugin_path(*parts), HOME)


def check_key(k):
    if not isinstance(k, str) or not KEY_RE.fullmatch(k) or k.lower() in RESERVED or k.lower().startswith(("tmp", "play-")):
        raise ValueError("Некоректний ідентифікатор гри")
    return k


GAME_MARKER = ".oldgames-game.json"
TMP_DIR = ".tmp"
TMP_MARKER = ".oldgames-tmp"


def owned(d, k):
    m = Path(d)/GAME_MARKER
    try:
        return not m.is_symlink() and json.loads(m.read_text("utf8")).get("key") == k
    except (OSError, ValueError, AttributeError):
        return False


def write_marker(d, k):
    (Path(d)/GAME_MARKER).write_text(json.dumps(dict(key=k, by="OldGames", created=int(time.time()))), "utf8")


def game_dir(row, k, marker=True):
    """Тека гри OldGames: корінь без symlink, тека — не symlink і не точка монтування, з маркером належності."""
    check_key(k)
    base = Path(drive(row.get("disk", "internal")))
    root = base.resolve()
    d = base/k
    if d.is_symlink() or not d.is_dir() or d.resolve().parent != root or os.path.ismount(d):
        raise ValueError("Шлях не належить OldGames")
    if marker and not owned(d, k):
        raise ValueError("У теці гри немає маркера OldGames — плагін її не чіпатиме")
    return d


def tmp_root(root):
    """Власна тимчасова тека плагіна на носії (<носій>/Games/OldGames/.tmp)."""
    d = Path(root)/TMP_DIR
    d.mkdir(parents=True, exist_ok=True)
    if d.is_symlink():
        raise ValueError("Тимчасова тека — символьне посилання")
    return d


def clean_tmp(root, age=3600, now=None):
    """Прибирає лише власні тимчасові теки (з маркером OldGames), старші за годину."""
    d = Path(root)/TMP_DIR
    if not d.is_dir() or d.is_symlink():
        return 0
    n = 0
    for p in d.iterdir():
        if p.is_symlink() or not p.is_dir() or not (p/TMP_MARKER).is_file():
            continue
        if (now or time.time())-(p/TMP_MARKER).stat().st_mtime > age:
            shutil.rmtree(p, ignore_errors=True)
            n += 1
    return n


def read_vdf(data):
    """Бінарний VDF Steam (shortcuts.vdf) → dict."""
    pos = 0

    def cstr():
        nonlocal pos
        end = data.index(b"\0", pos)
        v = data[pos:end].decode("utf8", "replace")
        pos = end+1
        return v

    def obj():
        nonlocal pos
        out = {}
        while pos < len(data):
            t = data[pos]
            pos += 1
            if t == 8:
                return out
            key = cstr()
            if t == 0:
                out[key] = obj()
            elif t == 1:
                out[key] = cstr()
            elif t == 2:
                out[key] = int.from_bytes(data[pos:pos+4], "little", signed=True)
                pos += 4
            elif t in (3, 4, 6):
                pos += 4
            elif t == 7:
                out[key] = int.from_bytes(data[pos:pos+8], "little")
                pos += 8
            else:
                raise ValueError("Невідомий тип VDF")
        return out
    return obj()


def shortcut_owner(appid, k):
    """Профіль Steam, у якому ярлик appid веде саме на ROOT/play-<key> (інакше None)."""
    try:
        appid = int(appid)
    except (TypeError, ValueError):
        return None
    want = str(ROOT/f"play-{k}")
    for vdf in (STEAM/"userdata").glob("*/config/shortcuts.vdf"):
        try:
            if vdf.is_symlink():
                continue
            data = read_vdf(vdf.read_bytes())
        except (OSError, ValueError):
            continue
        for e in (data.get("shortcuts") or {}).values():
            if not isinstance(e, dict):
                continue
            aid = next((v for kk, v in e.items() if kk.lower() == "appid" and isinstance(v, int)), None)
            exe = next((v for kk, v in e.items() if kk.lower() == "exe" and isinstance(v, str)), "").strip().strip('"')
            if aid is not None and (aid & 0xffffffff) == appid and exe == want:
                return vdf.parent.parent
    return None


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


def open_nofollow(path, flags=os.O_RDONLY, mode=0o600):
    """Відкрити файл без слідування symlink і переконатися, що це звичайний файл (HIGH-02)."""
    fd = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0), mode)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"Не звичайний файл: {path}")
    except BaseException:
        os.close(fd)
        raise
    if os.name != "posix" and Path(path).is_symlink():   # Windows: O_NOFOLLOW немає
        os.close(fd)
        raise ValueError(f"Символьне посилання: {path}")
    return fd


def write_atomic(path, data):
    """Атомарний запис через унікальний тимчасовий файл у тій самій теці; ціль-symlink не допускається."""
    path = Path(path)
    if path.is_symlink():
        raise ValueError(f"Символьне посилання: {path}")
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="."+path.name[:40]+".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


TOOL_TIMEOUT = 4*3600          # загальний тайм-аут розпакування архіватором
TOOL_IDLE = 15*60              # без приросту даних
LIST_TIMEOUT = 300             # читання списку вмісту
LIST_LIMIT = 64*MIB            # обсяг виводу списку


def limits_preexec(fsize=None, cpu=None, mem=None):
    """RLIMIT для зовнішніх архіваторів (HIGH-04): розмір файлу, час CPU, віртуальна пам'ять."""
    if os.name != "posix":
        return None

    def fn():
        import resource
        for lim, val in ((getattr(resource, "RLIMIT_FSIZE", None), fsize), (getattr(resource, "RLIMIT_CPU", None), cpu), (getattr(resource, "RLIMIT_AS", None), mem)):
            if lim is not None and val:
                try:
                    resource.setrlimit(lim, (int(val), int(val)))
                except (ValueError, OSError):
                    pass
        try:
            os.nice(5)
        except OSError:
            pass
    return fn


class Watchdog(threading.Thread):
    """Завершує групу процесів при тайм-ауті, скасуванні або відсутності прогресу (progress() → число)."""

    def __init__(self, proc, timeout, stop=None, idle=None, progress=None, check=None):
        super().__init__(daemon=True)
        self.proc, self.deadline, self.stop, self.idle, self.progress, self.check = proc, time.monotonic()+timeout, stop, idle, progress, check
        self.reason = None
        self._done = threading.Event()

    def run(self):
        last, last_t = None, time.monotonic()
        while not self._done.wait(1):
            if self.proc.poll() is not None:
                return
            now = time.monotonic()
            reason = None
            if now > self.deadline:
                reason = "перевищено час обробки архіву"
            elif self.stop is not None and self.stop.is_set():
                reason = "скасовано"
            elif self.check is not None:
                reason = self.check()
            if not reason and self.progress is not None and self.idle:
                try:
                    cur = self.progress()
                except OSError:
                    cur = last
                if cur != last:
                    last, last_t = cur, now
                elif now-last_t > self.idle:
                    reason = "архіватор не робить прогресу"
            if reason:
                self.reason = reason
                kill_group(self.proc)
                return

    def finish(self):
        self._done.set()


def run_capped(cmd, timeout=LIST_TIMEOUT, limit=LIST_LIMIT, merge=True):
    """Вивід команди потоково з лімітом обсягу й загальним тайм-аутом (HIGH-04). Повертає (код, байти)."""
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT if merge else subprocess.DEVNULL,
                            env=clean_env(), start_new_session=True, preexec_fn=limits_preexec(cpu=timeout, mem=4*GIB))
    dog = Watchdog(proc, timeout)
    dog.start()
    out = bytearray()
    try:
        while chunk := proc.stdout.read(65536):
            out += chunk
            if len(out) > limit:
                kill_group(proc)
                raise ValueError("Завеликий список вмісту архіву")
        proc.wait(timeout=30)
    finally:
        dog.finish()
        if proc.poll() is None:
            kill_group(proc)
        proc.stdout.close()
    if dog.reason:
        raise ValueError("Читання архіву: "+dog.reason)
    return proc.returncode, bytes(out)


LOCK_NAME = ".oldgames.lock"


class GameLock:
    """Міжпроцесне блокування гри (HIGH-06): oldgames-run.py тримає спільне на час гри/інсталятора,
    бекенд — виключне на час видалення, фіксів і встановлення. На системах без fcntl — без блокування."""

    def __init__(self, folder, exclusive=True):
        self.path, self.exclusive, self.fd = Path(folder)/LOCK_NAME, exclusive, None

    def acquire(self):
        try:
            import fcntl
        except ImportError:
            return self
        fd = open_nofollow(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, (fcntl.LOCK_EX if self.exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise ValueError("Гра запущена або з нею вже виконується інша операція")
        self.fd = fd
        return self

    def release(self):
        if self.fd is not None:
            try:
                import fcntl
                fcntl.flock(self.fd, fcntl.LOCK_UN)
            except (ImportError, OSError):
                pass
            os.close(self.fd)
            self.fd = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *a):
        self.release()
        return False


def installer_gate(folder, row):
    """Єдина перевірка перед будь-яким запуском інсталятора (тихо, вручну, через скрипт Steam) — HIGH-05.
    Архів з ~/Downloads: потрібне підтвердження SHA-256 архіву, а файл інсталятора не мав змінитися."""
    rel = row.get("installer") or ""
    if not rel or not valid_exe(folder, rel):
        raise ValueError("Інсталятор не знайдено")
    if row.get("source") == "local":
        sha = (row.get("sha256_list") or [""])[0]
        if not sha or row.get("installer_confirmed") != sha:
            raise ValueError("Інсталятор з локального архіву не підтверджено в OldGames")
        want = row.get("installer_sha256")
        if not want or sha256_file(Path(folder).joinpath(*safe_name(rel))) != want:
            raise ValueError("Файл інсталятора змінився після підтвердження — запуск скасовано")
    return Path(folder).joinpath(*safe_name(rel))


def kill_group(proc, wait=10):
    """Завершити процес разом із нащадками (start_new_session=True): TERM, потім KILL."""
    for sig in (signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
        try:
            os.killpg(proc.pid, sig) if hasattr(os, "killpg") else proc.kill()
        except (ProcessLookupError, PermissionError, OSError):
            pass
        try:
            proc.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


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


def copy_local(src, dst, task=None):
    """Імпорт: відкрити один раз без слідування symlink, скопіювати в тимчасову теку і порахувати SHA-256 (HIGH-08)."""
    if src is None:
        raise ValueError("Архів не знайдено в ~/Downloads")
    fd = os.open(src, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    h = hashlib.sha256()
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("Це не звичайний файл")
        if st.st_size+GIB > space(Path(dst).parent):
            raise Stop("Недостатньо місця для копії архіву")
        done = 0
        with open(dst, "xb") as w:
            while block := f.read(MIB):
                if task is not None and task.stop.is_set():
                    raise Stop("Скасовано")
                h.update(block)
                w.write(block)
                done += len(block)
                if task is not None:
                    task.set(pct=None, status=f"Копіюю архів · {done/MIB:.0f} / {st.st_size/MIB:.0f} МіБ")
    return h.hexdigest()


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

ORDER = ["download", "unpack", "disc", "install", "detect", "fixes", "steam"]
WEIGHTS = {"download": 43, "unpack": 20, "disc": 10, "install": 20, "detect": 3, "fixes": 2, "steam": 2}
STAGE_NAMES = {"download": "Завантаження", "unpack": "Розпакування", "disc": "Читання ISO", "install": "Встановлення", "detect": "Пошук гри", "fixes": "Фікси", "steam": "Додавання в Steam"}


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
        self.source = ""
        self.sha256 = ""
        self.part_index, self.part_count = 0, 1
        self.paused_until = 0
        self.resume = threading.Event()
        self.row = None
        self.created = None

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
                    rate=round(self.rate, 2), status=self.status, error=self.error, warning=self.warning, finished=self.finished,
                    source=self.source, sha256=self.sha256, paused_until=int(self.paused_until or 0))


def guard(task, path):
    if task.stop.is_set():
        raise Stop("Скасовано")
    if space(path) < GIB:
        raise Stop("Мало місця. Виберіть інший диск.")


def report(task, label, size, start, total=0, base=0):
    rate = max(0, size-base)/max(.1, time.monotonic()-start)/MIB
    frac = min(.99, size/total) if total else 0
    pn = max(1, task.part_count)
    part = f" · частина {task.part_index+1}/{pn}" if pn > 1 else ""
    task.set(pct=(task.part_index+frac)/pn if total else None, status=f"{label}{part} · {size/MIB:.1f} МіБ · {rate:.1f} МіБ/с", bytes=size, total=total, rate=rate)


# ---------------------------------------------------------------- завантаження

# ---------------------------------------------------------------- MEGA: власний відновлюваний клієнт (замість megadl)
import struct as _struct
import ctypes as _ctypes
import ctypes.util as _ctypes_util

MEGA_API = "https://g.api.mega.co.nz/cs"
MEGA_HOSTS = ("mega.co.nz", "mega.nz", "mega.io", "userstorage.mega.co.nz")
MEGA_PAUSE = 45*60        # повтор після вичерпання квоти
MEGA_BIG = int(4.5*GIB)   # більше — попередження «кілька заходів»
PARTIAL_DIR = ".partial"


class MegaQuota(Exception):
    """Ліміт передачі MEGA (HTTP 509, -17 або обрив без даних)."""


class MegaError(ValueError):
    pass


MEGA_CODES = {-2: "некоректний запит", -3: "сервер MEGA зайнятий", -4: "забагато запитів", -9: "файл не знайдено або видалено", -11: "доступ заборонено",
              -16: "файл заблоковано", -17: "вичерпано ліміт передачі", -18: "MEGA тимчасово недоступна"}


class AesLib:
    """AES-128 через libcrypto (ctypes): CTR для розшифрування, CBC для MAC."""

    def __init__(self):
        names = [_ctypes_util.find_library("crypto"), "libcrypto.so.3", "libcrypto.so", "libcrypto-3-x64", "libcrypto-3", "libcrypto-1_1-x64"]
        err = None
        for n in names:
            if not n:
                continue
            try:
                self.lib = _ctypes.CDLL(n)
                break
            except OSError as e:
                err = e
        else:
            raise OSError(f"libcrypto недоступна: {err}")
        L = self.lib
        L.EVP_CIPHER_CTX_new.restype = _ctypes.c_void_p
        L.EVP_CIPHER_CTX_free.argtypes = [_ctypes.c_void_p]
        L.EVP_aes_128_ctr.restype = _ctypes.c_void_p
        L.EVP_aes_128_cbc.restype = _ctypes.c_void_p
        L.EVP_EncryptInit_ex.argtypes = [_ctypes.c_void_p, _ctypes.c_void_p, _ctypes.c_void_p, _ctypes.c_char_p, _ctypes.c_char_p]
        L.EVP_EncryptUpdate.argtypes = [_ctypes.c_void_p, _ctypes.c_char_p, _ctypes.POINTER(_ctypes.c_int), _ctypes.c_char_p, _ctypes.c_int]
        L.EVP_CIPHER_CTX_set_padding.argtypes = [_ctypes.c_void_p, _ctypes.c_int]

    def _run(self, cipher, key, iv, data):
        L = self.lib
        ctx = L.EVP_CIPHER_CTX_new()
        if not ctx:
            raise OSError("EVP_CIPHER_CTX_new")
        try:
            if L.EVP_EncryptInit_ex(ctx, cipher, None, key, iv) != 1:
                raise OSError("EVP_EncryptInit_ex")
            L.EVP_CIPHER_CTX_set_padding(ctx, 0)
            out = _ctypes.create_string_buffer(len(data)+32)
            n = _ctypes.c_int(0)
            if L.EVP_EncryptUpdate(ctx, out, _ctypes.byref(n), data, len(data)) != 1:
                raise OSError("EVP_EncryptUpdate")
            return out.raw[:n.value]
        finally:
            L.EVP_CIPHER_CTX_free(ctx)

    def ctr(self, key, iv, data):
        return self._run(self.lib.EVP_aes_128_ctr(), key, iv, data)

    def cbc(self, key, iv, data):
        return self._run(self.lib.EVP_aes_128_cbc(), key, iv, data)


class AesCli:
    """Запасний варіант: /usr/bin/openssl enc (по процесу на виклик)."""

    def __init__(self):
        self.bin = shutil.which("openssl")
        if not self.bin:
            raise OSError("openssl не знайдено")

    def _run(self, mode, key, iv, data):
        res = subprocess.run([self.bin, "enc", "-"+mode, "-nopad", "-K", key.hex(), "-iv", iv.hex()], input=data, capture_output=True, timeout=120, env=clean_env())
        if res.returncode:
            raise OSError("openssl: "+res.stderr.decode("utf8", "replace")[:200])
        return res.stdout

    def ctr(self, key, iv, data):
        return self._run("aes-128-ctr", key, iv, data)

    def cbc(self, key, iv, data):
        return self._run("aes-128-cbc", key, iv, data)


_AES = []


def aes_backend():
    if not _AES:
        for cls in (AesLib, AesCli):
            try:
                _AES.append(cls())
                break
            except OSError as e:
                log.warning("OldGames AES %s: %s", cls.__name__, e)
        else:
            raise ValueError("Для MEGA потрібна libcrypto або openssl")
    return _AES[0]


def b64url(s):
    s = s.replace("-", "+").replace("_", "/").replace(",", "")
    return base64.b64decode(s+"="*(-len(s) % 4))


def mega_link(url):
    """https://mega.nz/file/<handle>#<key> → (handle, aes_key, nonce, meta_mac)."""
    m = re.fullmatch(r"https://(?:www\.)?mega\.(?:nz|co\.nz)/file/([\w-]+)#([\w-]+)", url or "")
    if not m:
        raise MegaError("Непідтримуване посилання MEGA")
    try:
        raw = b64url(m[2])
    except ValueError:
        raw = b""
    if len(raw) != 32:
        raise MegaError("Некоректний ключ посилання MEGA")
    w = _struct.unpack(">8I", raw)
    key = _struct.pack(">4I", w[0] ^ w[4], w[1] ^ w[5], w[2] ^ w[6], w[3] ^ w[7])
    return m[1], key, _struct.pack(">2I", w[4], w[5]), (w[6], w[7])


def mega_chunks(size):
    """Межі чанків MEGA: 128К, 256К … 1 МБ, далі по 1 МБ."""
    out, pos, step = [], 0, 1
    while pos < size:
        n = min(step*131072 if step < 8 else 1048576, size-pos)
        out.append((pos, n))
        pos += n
        step += 1
    return out


def mega_ctr_iv(nonce, offset):
    if offset % 16:
        raise ValueError("offset має бути кратним 16")
    return nonce+_struct.pack(">Q", offset//16)


def mega_chunk_mac(aes, key, nonce, plain):
    pad = plain+b"\0"*(-len(plain) % 16)
    return aes.cbc(key, nonce+nonce, pad)[-16:]


def mega_file_mac(aes, key, macs):
    if not macs:
        return (0, 0)
    last = aes.cbc(key, b"\0"*16, b"".join(macs))[-16:]
    m = _struct.unpack(">4I", last)
    return (m[0] ^ m[1], m[2] ^ m[3])


def mega_api(cmd, seq=[0]):
    seq[0] += 1
    body = json.dumps([cmd]).encode()
    req = Request(f"{MEGA_API}?id={int(time.time())}{seq[0]}", data=body, headers={"User-Agent": f"OldGames-Decky/{VERSION}", "Content-Type": "application/json"})
    from urllib.error import HTTPError
    try:
        with build_opener(HTTPSHandler(context=tls_context())).open(req, timeout=30) as f:
            data = json.loads(f.read(1000000).decode("utf8"))
    except HTTPError as e:
        if e.code == 509:
            raise MegaQuota("HTTP 509")
        raise
    if isinstance(data, int):
        data = [data]
    res = data[0] if isinstance(data, list) and data else data
    if isinstance(res, int) and res < 0:
        if res == -17:
            raise MegaQuota("-17")
        raise MegaError("MEGA: "+MEGA_CODES.get(res, f"помилка {res}"))
    if not isinstance(res, dict):
        raise MegaError("MEGA: несподівана відповідь")
    return res


def partial_paths(root, key, handle):
    d = Path(root)/PARTIAL_DIR
    if d.is_symlink():
        raise ValueError("Тека часткових завантажень — символьне посилання")
    d.mkdir(parents=True, exist_ok=True)
    no_symlinks(d, Path(root).parent)
    check_key(key)
    if not re.fullmatch(r"[\w-]{6,64}", handle):
        raise MegaError("Некоректне посилання MEGA")
    return d/f"{key}-{handle}.part", d/f"{key}-{handle}.json"


class MegaRedirect(HTTPRedirectHandler):
    def redirect_request(self, r, f, c, m, h, u):
        p = urlsplit(u)
        if p.scheme != "https" or not any(p.hostname == x or (p.hostname or "").endswith("."+x) for x in MEGA_HOSTS):
            raise MegaError("MEGA переспрямувала на невідомий хост")
        return super().redirect_request(r, f, c, m, h, u)


def mega_verify_partial(fd, chunks, offset, saved, aes, akey, nonce):
    """HIGH-03: перерахувати MAC уже записаної частини з фактичного вмісту файлу.
    Повертає (перевірений offset, macs): з першого невідповідного чанку хвіст відкидається."""
    macs = []
    good = 0
    for i, (cs, cl) in enumerate(chunks):
        if cs+cl > offset:
            break
        os.lseek(fd, cs, os.SEEK_SET)
        data = b""
        while len(data) < cl:
            piece = os.read(fd, cl-len(data))
            if not piece:
                break
            data += piece
        if len(data) != cl:
            break
        m = mega_chunk_mac(aes, akey, nonce, data)
        if i < len(saved) and saved[i] != m:
            break
        macs.append(m)
        good = cs+cl
    return good, macs


def mega_fetch(url, dst, task, key, root, api=mega_api, opener=None, aes=None):
    """Завантажити й розшифрувати файл MEGA з продовженням: частковий файл <носій>/Games/OldGames/.partial/<key>-<handle>.part
    + маніфест. Збій мережі — файл лишається; скасування — видаляється. При продовженні вже записане перевіряється за MAC."""
    handle, akey, nonce, want_mac = mega_link(url)
    aes = aes or aes_backend()
    part, man = partial_paths(root, key, handle)
    info = api({"a": "g", "g": 1, "ssl": 2, "p": handle})
    size = int(info.get("s") or 0)
    dl = info.get("g") or ""
    p = urlsplit(dl)
    if p.scheme != "https" or not any(p.hostname == h or (p.hostname or "").endswith("."+h) for h in MEGA_HOSTS):
        raise MegaError("MEGA повернула невідому або незахищену адресу завантаження")
    if size <= 0:
        raise MegaError("MEGA: порожній файл")
    if size+GIB > space(part.parent):
        raise Stop("Недостатньо місця для архіву")
    saved, offset = [], 0
    try:
        fdm = open_nofollow(man)
        with os.fdopen(fdm, "rb") as f:
            old = json.loads(f.read(4*MIB).decode("utf8"))
        if old.get("handle") == handle and old.get("size") == size:
            saved = [bytes.fromhex(x) for x in old.get("macs", [])]
            offset = int(old.get("offset", 0))
    except (OSError, ValueError, TypeError):
        pass
    chunks = mega_chunks(size)
    starts = [c[0] for c in chunks]
    fd = open_nofollow(part, os.O_RDWR | os.O_CREAT)   # HIGH-02: не йти за symlink, лише звичайний файл
    macs = []
    try:
        if offset:
            task.set(pct=None, status="MEGA · перевіряю вже завантажене…")
            offset, macs = mega_verify_partial(fd, chunks, min(offset, os.fstat(fd).st_size), saved, aes, akey, nonce)
        os.ftruncate(fd, offset)
        task.total = size
        started, base = time.monotonic(), offset

        def save_state():
            write_atomic(man, json.dumps(dict(handle=handle, size=size, offset=offset, macs=[x.hex() for x in macs])).encode())
        try:
            if offset < size:
                req = Request(dl, headers={"User-Agent": f"OldGames-Decky/{VERSION}", "Range": f"bytes={offset}-"})
                from urllib.error import HTTPError
                try:
                    resp = (opener or build_opener(MegaRedirect, HTTPSHandler(context=tls_context()))).open(req, timeout=60)
                except HTTPError as e:
                    if e.code in (509, 429):
                        raise MegaQuota(f"HTTP {e.code}")
                    raise
                got_any = False
                last_save = time.monotonic()
                with resp:
                    if offset:
                        cr = str((getattr(resp, "headers", None) or {}).get("Content-Range", ""))
                        if getattr(resp, "status", 206) != 206 or not cr.startswith(f"bytes {offset}-"):
                            raise MegaError("MEGA не підтвердила продовження з потрібного місця")
                    idx = starts.index(offset)
                    buf = b""
                    os.lseek(fd, offset, os.SEEK_SET)
                    while idx < len(chunks):
                        guard(task, part.parent)
                        cstart, clen = chunks[idx]
                        try:
                            block = resp.read(min(MIB, clen-len(buf)))
                        except OSError:
                            block = b""
                        if not block:
                            if not got_any:
                                raise MegaQuota("обрив без даних")
                            raise ConnectionError("з’єднання з MEGA перервано")
                        got_any = True
                        buf += block
                        if len(buf) < clen:
                            continue
                        plain = aes.ctr(akey, mega_ctr_iv(nonce, cstart), buf)
                        macs.append(mega_chunk_mac(aes, akey, nonce, plain))
                        os.write(fd, plain)
                        offset = cstart+clen
                        buf = b""
                        idx += 1
                        report(task, "MEGA", offset, started, size, base)
                        if time.monotonic()-last_save > 2:
                            os.fsync(fd)
                            save_state()
                            last_save = time.monotonic()
            os.fsync(fd)
            save_state()
        except Stop:
            raise
        except BaseException:
            try:
                os.fsync(fd)
                save_state()               # частковий файл НЕ видаляємо — продовжимо з цього місця
            except (OSError, ValueError):
                pass
            raise
    except Stop:
        os.close(fd)
        fd = None
        part.unlink(missing_ok=True)   # «Скасувати» видаляє частковий файл
        man.unlink(missing_ok=True)
        raise
    finally:
        if fd is not None:
            os.close(fd)
    if mega_file_mac(aes, akey, macs) != tuple(want_mac) or len(macs) != len(chunks):
        part.unlink(missing_ok=True)
        man.unlink(missing_ok=True)
        raise MegaError("Перевірка цілісності MEGA (MAC) не пройшла — файл пошкоджено, завантаження почнеться заново")
    if part.is_symlink() or Path(dst).is_symlink():
        raise ValueError("Небезпечний шлях завантаження")
    os.replace(part, dst)
    man.unlink(missing_ok=True)
    return size


def mega_ready():
    try:
        aes_backend()
        return True
    except ValueError:
        return False


def mega_with_pause(url, dst, task, key, root, fetch=None, pause=MEGA_PAUSE, retries=5):
    """MEGA з автоматичними паузами на квоті та короткими повторами на обривах."""
    fetch = fetch or mega_fetch
    fails = 0
    while True:
        try:
            return fetch(url, dst, task, key, root)
        except MegaQuota as e:
            fails = 0
            task.paused_until = time.time()+pause
            when = datetime.fromtimestamp(task.paused_until).strftime("%H:%M")
            log.info("OldGames MEGA quota (%s), пауза до %s", e, when)
            task.resume.clear()
            task.set(pct=None, status=f"Пауза — ліміт MEGA 5 ГБ, продовжу автоматично ~о {when}", rate=0.0)
            while time.time() < task.paused_until and not task.stop.is_set() and not task.resume.is_set():
                task.stop.wait(5)
            task.paused_until = 0
            if task.stop.is_set():
                _drop_partial(url, key, root)
                raise Stop("Скасовано")
            task.set(status="MEGA · продовжую…")
        except (ConnectionError, TimeoutError, OSError) as e:
            if isinstance(e, Stop):
                raise
            fails += 1
            if fails > retries:
                raise ValueError("з’єднання з MEGA постійно обривається — частковий файл збережено, спробуйте пізніше")
            task.set(status=f"MEGA · обрив з’єднання, повтор {fails}/{retries}…")
            task.stop.wait(min(60, 5*fails))
            if task.stop.is_set():
                _drop_partial(url, key, root)
                raise Stop("Скасовано")


def _drop_partial(url, key, root):
    try:
        handle = mega_link(url)[0]
        for p in partial_paths(root, key, handle):
            p.unlink(missing_ok=True)
    except (ValueError, OSError):
        pass


def transfer(label, url, src, task, estimate=0, key="", root=None):
    start = time.monotonic()
    if label == "MEGA":
        mega_with_pause(url, src, task, key or task.key, root or src.parent)
        return
    if label == "MediaFire" and urlsplit(url).hostname in ("mediafire.com", "www.mediafire.com"):
        from urllib.error import HTTPError
        try:
            html = page(url)
        except HTTPError as e:
            if e.code in (403, 429, 503):
                raise ValueError(MEDIAFIRE_CHECK)
            raise
        match = re.search(r'href="(https://download[\w.-]*\.mediafire(?:usercontent)?\.com/[^"]+)"', html)
        if not match:
            raise ValueError(MEDIAFIRE_CHECK)
        url = unescape(match[1])
    with fetch(url) as f, src.open("wb") as w:
        total = int(f.headers.get("Content-Length") or 0) or estimate
        if total+GIB > space(src.parent):
            raise Stop("Недостатньо місця для архіву")
        while block := f.read(MIB):
            guard(task, src.parent)
            if not w.tell():
                check_head(block, src.name)
            w.write(block)
            report(task, label, w.tell(), start, total)


MEDIAFIRE_CHECK = "MediaFire вимагає перевірку в браузері — завантажте файл у браузері й натисніть «Імпорт з файлу»"


def download(uid, src, task, preferred, estimate=0, key="", root=None):
    errors = []
    for label, url in sorted(sources(uid), key=lambda x: x[0] != "MEGA"):
        if preferred and preferred != label:
            continue
        guard(task, src.parent)
        task.set(status=f"{label} · підключення…")
        try:
            transfer(label, url, src, task, estimate, key=key, root=root)
            verify_download(src, src.name)
            return label
        except Stop:
            raise
        except Exception as e:
            src.unlink(missing_ok=True)
            reason = str(e) if isinstance(e, ValueError) else str(getattr(e, "code", type(e).__name__))
            if reason == "403":
                reason = MEDIAFIRE_CHECK if label == "MediaFire" else "відкрийте в браузері для підтвердження"
            if label == "MediaFire" and reason == MEDIAFIRE_CHECK:
                errors.append(reason)
            else:
                errors.append(label+" — "+reason)
    raise ValueError((" / ".join(errors) or "Джерело не підтримується")+". Доступний «Імпорт з файлу».")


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
    with subprocess.Popen([tar, "-cf", "-", "@"+str(image)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=clean_env(), start_new_session=True,
                          preexec_fn=limits_preexec(cpu=TOOL_TIMEOUT)) as proc:
        prog = {"done": done}
        dog = Watchdog(proc, TOOL_TIMEOUT, task.stop, TOOL_IDLE, lambda: prog["done"])
        dog.start()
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
                            prog["done"] = done
                            if total:
                                task.set(pct=min(.99, done/total))
            proc.stdout.close()
            if proc.wait(timeout=60):
                raise ValueError("Не вдалося прочитати ISO повністю")
        except (tarfile.TarError, OSError, ValueError):
            if dog.reason:
                raise ValueError("ISO: "+dog.reason)
            raise
        finally:
            dog.finish()
            if proc.poll() is None:
                kill_group(proc)
    if dog.reason:
        raise ValueError("ISO: "+dog.reason)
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
            key = "/".join(parts).lower()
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
    post_extract(dest, task)


MAGIC = [((".zip",), b"PK"), ((".rar",), b"Rar!"), ((".7z", ".7z.001"), b"7z\xbc\xaf\x27\x1c"), ((".exe",), b"MZ"), ((".msi",), b"\xd0\xcf\x11\xe0"), ((".cab",), b"MSCF")]


def expected_magic(name):
    low = (name or "").lower()
    v = volume_part(low)
    if v:
        if low.endswith(".rar") or re.search(r"\.r\d{2}$", low):
            return b"Rar!"  # кожен том RAR має сигнатуру
        return MAGIC[2][1] if v[1] == 1 else None
    for exts, magic in MAGIC:
        if low.endswith(exts):
            return magic
    return None


def check_head(block, name):
    head = block[:64].lstrip().lower()
    if head.startswith((b"<!doctype", b"<html", b"<?xml", b"{")):
        raise ValueError("сервер віддав сторінку замість файлу")
    magic = expected_magic(name)
    if magic and not block.startswith(magic):
        raise ValueError("відповідь не схожа на "+(Path(name).suffix.lstrip(".").upper() or "файл гри"))


def verify_download(path, name):
    path = Path(path)
    low = (name or path.name).lower()
    if low.endswith(".zip") and not volume_part(low):
        if not zipfile.is_zipfile(path):
            raise ValueError("некоректний ZIP")
        return
    with open(path, "rb") as f:
        head = f.read(64)
        if low.endswith(".iso"):
            f.seek(0x8001)
            if f.read(5) not in (b"CD001", b"BEA01"):
                raise ValueError("некоректний образ ISO")
            return
    check_head(head, low)


def safe_file_name(name):
    name = Path(str(name).replace("\\", "/")).name
    name = re.sub(r"[^\w.()\[\] +-]", "_", name).strip(". ")
    return name[:200] or "download.bin"


def parse_7z_slt(text):
    """Вивід `7z l -slt` → записи (шлях, розмір, тека, посилання). Блок самого архіву (з Type =) пропускається."""
    blocks, cur = [], {}
    for line in text.splitlines()+[""]:
        line = line.rstrip("\r")
        if not line.strip():
            if "Path" in cur and "Type" not in cur:
                blocks.append(cur)
            cur = {}
            continue
        if " = " in line:
            k, v = line.split(" = ", 1)
            cur[k.strip()] = v
        elif line.rstrip().endswith(" ="):
            cur[line.rstrip()[:-2].strip()] = ""
    out = []
    for e in blocks:
        attrs = e.get("Attributes", "")
        link = bool(e.get("Symbolic Link") or e.get("Link") or e.get("Hard Link")) or bool(re.search(r"(^|[\s_-])l[rwxsStT-]{9}", attrs))
        if re.search(r"(^|[\s_-])[bcps][rwxsStT-]{9}", attrs):
            raise ValueError("Архів містить спеціальні файли — відмова")
        out.append(dict(path=e["Path"], size=int(e.get("Size") or 0), dir=e.get("Folder") == "+" or attrs.startswith("D"), link=link))
    return out


def parse_bsdtar_tv(text):
    """Вивід `bsdtar -tvf` → записи; посилання (l/h) позначаються."""
    out = []
    for line in text.splitlines():
        if not line.strip():
            continue
        m = re.match(r"^([-dlbcpsh])[rwxsStT-]{9}\S*\s+\d+\s+\S+\s+\S+\s+(\d+)\s+\S+\s+\d+\s+[\d:]+\s+(.+)$", line)
        if not m:
            raise ValueError("Не вдалося прочитати вміст архіву")
        kind, size, name = m[1], int(m[2]), m[3]
        if kind in "bcps":
            raise ValueError("Архів містить спеціальні файли — відмова")
        link = kind in "lh"
        if link:
            name = re.split(r" -> | link to ", name)[0]
        out.append(dict(path=name, size=size, dir=kind == "d", link=link))
    return out


def check_listing(entries, free):
    """Перевірка вмісту архіву ДО розпакування: шляхи, посилання, ліміти."""
    if not entries:
        raise ValueError("Архів порожній або не читається")
    total = 0
    for e in entries:
        parts = safe_name(e["path"], "архіві")
        if parts and parts[0].lower() == "prefix":
            raise ValueError("Небезпечний шлях в архіві")
        if e.get("link"):
            raise ValueError("Архів містить символьні посилання — відмова")
        total += max(0, int(e.get("size") or 0))
    if len(entries) > 60000 or total > min(60*GIB, free-GIB):
        raise ValueError(f"Для розпакування потрібно {total/GIB:.1f} ГіБ і 1 ГіБ запасу. Ліміт 60 ГіБ та 60000 файлів.")
    return total


SEVEN_PASS = "-pOLDGAMES"  # без запиту пароля: зашифрований архів просто не відкриється


def archive_tool(src):
    """Як читати архів: 7z (rar/7z/cab/iso, багатотомні) або bsdtar. Повертає (команда розпакування, записи)."""
    seven = shutil.which("7z") or shutil.which("7zz") or shutil.which("7za")
    tar = shutil.which("bsdtar")
    multi = volume_part(src.name) is not None
    if seven:
        code, out = run_capped([seven, "l", "-slt", "-ba", SEVEN_PASS, str(src)])
        text = out.decode("utf8", "replace")
        if code == 0 and "Path = " in text:
            return [seven, "x", "-y", "-bd", SEVEN_PASS, "-o"+"{dest}", str(src)], parse_7z_slt(text)
        err = out.lower()
        if b"password" in err or b"encrypted" in err:
            raise ValueError("Архів захищено паролем")
        if multi or not tar:
            raise ValueError("Не вдалося прочитати архів")
    if tar and not multi:
        code, out = run_capped([tar, "-tvf", str(src)], merge=False)
        if code:
            raise ValueError("Не вдалося прочитати архів")
        return [tar, "-xf", str(src), "-C", "{dest}", "--no-same-owner", "--no-same-permissions"], parse_bsdtar_tv(out.decode("utf8", "replace"))
    raise ValueError("Для цього формату потрібен 7z" if multi else "Для цього формату потрібен 7z або bsdtar")


def tool_extract(src, dest, task):
    src, dest = Path(src), Path(dest)
    cmd, entries = archive_tool(src)
    total = check_listing(entries, space(dest))
    biggest = max([int(e.get("size") or 0) for e in entries] or [0])
    cmd = [x.replace("{dest}", str(dest)) for x in cmd]
    cap = total+64*MIB
    with tempfile.TemporaryFile(dir=dest.parent) as err:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err, env=clean_env(), start_new_session=True,
                                preexec_fn=limits_preexec(fsize=biggest+MIB, cpu=TOOL_TIMEOUT))
        seen = {"size": 0}

        def over():
            if seen["size"] > cap:
                return "розпаковано більше, ніж заявлено в архіві"
            if space(dest) < GIB:
                return "закінчується місце на носії"
            return None
        dog = Watchdog(proc, TOOL_TIMEOUT, task.stop, TOOL_IDLE, lambda: seen["size"], over)
        dog.start()
        try:
            while proc.poll() is None:
                size = seen["size"] = dir_size(dest)
                task.set(pct=min(.99, size/max(total, 1)), status=f"Розпакування · {size/MIB:.0f} / {total/MIB:.0f} МіБ", bytes=size, total=total)
                task.stop.wait(1)
        finally:
            dog.finish()
            if proc.poll() is None:
                kill_group(proc)
        if task.stop.is_set():
            raise Stop("Скасовано")
        if dog.reason:
            raise ValueError("Розпакування зупинено: "+dog.reason)
        if dir_size(dest) > cap:
            raise ValueError("Розпаковано більше, ніж заявлено в архіві")
        if proc.returncode:
            err.seek(0)
            text = err.read(4000).lower()
            raise ValueError("Архів захищено паролем" if b"password" in text else "Не вдалося розпакувати архів")
    # підстраховка: посилання прибираємо, усе має лежати всередині dest
    base = dest.resolve()
    for root, dirs, names in os.walk(dest, followlinks=False):
        for n in dirs+names:
            p = Path(root)/n
            if p.is_symlink():
                p.unlink()
            elif not p.resolve().is_relative_to(base):
                raise ValueError("Небезпечний шлях в архіві")


def post_extract(dest, task):
    """ISO всередині архіву → Disc-N (ISO видаляється); перевірка, що є що запускати."""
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


def unpack_any(src, dest, task, name=""):
    """ZIP, RAR, 7z, CAB, багатотомні, ISO напряму, окремий EXE/MSI-інсталятор."""
    src, dest = Path(src), Path(dest)
    low = (name or src.name).lower()
    if low.endswith((".exe", ".msi")) and not volume_part(low):
        shutil.copyfile(src, dest/safe_file_name(name or src.name))
        task.set(pct=1, status="Інсталятор без архіву")
        task.drop("disc")
        return
    if low.endswith(".iso"):
        task.begin("disc", "Читання ISO…")
        task.drop("unpack")
        extract_disc(src, dest/"Disc-1", task, 0, src.stat().st_size or 1)
        post_extract(dest, task)
        return
    if zipfile.is_zipfile(src) and not volume_part(low):
        unpack(src, dest, task)
        return
    tool_extract(src, dest, task)
    post_extract(dest, task)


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

BLOCKED_ENV = {"LD_PRELOAD", "LD_LIBRARY_PATH", "PATH", "HOME", "USER", "PYTHONPATH", "PYTHONHOME", "STEAM_COMPAT_DATA_PATH", "STEAM_COMPAT_CLIENT_INSTALL_PATH", "STEAM_COMPAT_INSTALL_PATH",
               "WINEPREFIX", "WINELOADER", "WINESERVER", "WINEDLLPATH", "WINEARCH", "PROTON_LOG_DIR"}
# лише параметри Proton/Wine/DXVK/графіки (MEDIUM-03): решта змінних може змінити поведінку чужих програм
ENV_ALLOWED = re.compile(r"^(PROTON_\w+|DXVK_\w+|VKD3D_\w+|WINE\w*|MESA_\w+|RADV_\w+|__GL_\w+|SDL_\w+|MANGOHUD\w*|ENABLE_VKBASALT|LC_ALL|LANG|TZ|PULSE_LATENCY_MSEC|STAGING_\w+)$")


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
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", k) or k in BLOCKED_ENV or k.startswith("LD_") or not ENV_ALLOWED.match(k):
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
        if plan["mode"] == "installer":
            installer_gate(folder, row)
        lock = GameLock(folder, exclusive=False).acquire()
    except ValueError as e:
        print("OldGames: помилка запуску:", e, flush=True)
        return 1
    if lock.fd is not None:
        os.set_inheritable(lock.fd, True)   # блокування тримає Proton і всі процеси гри
    if plan["fallback"]:
        print(f"OldGames: вибраний Proton недоступний, використовую {plan['proton']}", flush=True)
    if (folder/"prefix").is_symlink() or (folder/"prefix/pfx").is_symlink():
        print("OldGames: префікс Proton — символьне посилання, запуск скасовано", flush=True)
        return 1
    (folder/"prefix").mkdir(exist_ok=True)
    os.chdir(plan["cwd"])
    os.environ.update(plan["env"])
    print("OldGames", VERSION, plan["mode"], plan["proton"], Path(plan["target"]).name, flush=True)
    if plan["mode"] == "game":
        os.execv(plan["argv"][0], plan["argv"])
    code = subprocess.call(plan["argv"])
    ws = wineserver(plan["argv"][0])
    if ws:
        try:
            subprocess.call([str(ws), "-w"], env=dict(os.environ, WINEPREFIX=str(folder/"prefix/pfx")), timeout=600)
        except subprocess.TimeoutExpired:
            pass
    lock.release()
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
            try:
                env = (p/"environ").read_bytes()
            except OSError:
                env = b""
            for entry in env.split(b"\0"):
                for var in (b"WINEPREFIX=", b"STEAM_COMPAT_DATA_PATH="):
                    if entry.startswith(var):
                        val = entry[len(var):].decode("utf8", "replace").rstrip("/")
                        if val == folder or val.startswith(folder+"/"):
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
    """Копія збережень: тимчасовий файл → перевірка CRC і кількості → атомарне перейменування. ("", 0) — нічого не знайдено."""
    files_ = save_sources(folder)
    if not files_:
        return "", 0
    d = plugin_dir("saves")
    d.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=f".{k}-", suffix=".zip")
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for p in files_:
                z.write(p, str(p.relative_to(folder)).replace("\\", "/"))
        with zipfile.ZipFile(tmp) as z:
            if z.testzip() is not None or len(z.namelist()) != len(files_):
                raise ValueError("Копія збережень пошкоджена — видалення скасовано")
        stamp = f"{datetime.now():%Y%m%d-%H%M%S}"
        target, n = d/f"{k}-{stamp}.zip", 1
        while target.exists():
            target, n = d/f"{k}-{stamp}-{n}.zip", n+1
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return str(target), len(files_)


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
    try:
        add("Резервні копії фіксів", plugin_dir("backups", k), "pdir")
    except ValueError:
        pass
    # Steam: лише якщо AppID підтверджено як ярлик OldGames саме цієї гри (shortcuts.vdf → ROOT/play-<key>).
    # compatdata не видаляємо ніколи — префікс OldGames лежить у теці гри.
    user = shortcut_owner(appid, k) if appid else None
    if user is not None:
        grid = user/"config/grid"
        if not grid.is_symlink():
            for suf in ("p.png", ".png", "_hero.png", "_logo.png", ".json", "p.jpg", ".jpg", "_hero.jpg", "_logo.jpg"):
                add("Обкладинка Steam", grid/f"{int(appid)}{suf}")
        sc = STEAM/"steamapps/shadercache"
        if not sc.is_symlink():
            add("Кеш шейдерів", sc/str(int(appid)), "dir")
    return items


# ---------------------------------------------------------------- фікси (база fixes.json) і довідка PCGamingWiki

FIX_HOSTS = ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com",
             "modbakery.donutteam.com", "donut-team.nyc3.digitaloceanspaces.com")
FIX_TYPES = {"dll_drop", "zip_extract", "ini_set", "env", "launch_exe"}
FIX_LIMIT = 300*MIB
BACKUP_DIR = ".oldgames_backup"


def fixdb_path():
    return Path(__file__).resolve().parent/"fixes.json"


def load_fixdb(path=None):
    try:
        data = json.loads(Path(path or fixdb_path()).read_text("utf8"))
    except (OSError, ValueError) as e:
        log.warning("OldGames fixes.json: %r", e)
        return {"library": {}, "games": []}
    return data if isinstance(data, dict) else {"library": {}, "games": []}


def norm_title(t):
    return " ".join(re.sub(r"[^\w]+", " ", unescape(t or "").lower().replace("&", " and ")).split())


def fix_problem(fix):
    """Чому запис фіксу некоректний (None — усе гаразд). Завантаження — лише з перевірених хостів і з sha256."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", str(fix.get("id", ""))):
        return "id"
    if fix.get("type") not in FIX_TYPES:
        return "type"
    url = fix.get("url")
    if url:
        p = urlsplit(url)
        if p.scheme != "https" or p.hostname not in FIX_HOSTS:
            return "url"
        if not re.fullmatch(r"[0-9a-f]{64}", str(fix.get("sha256", ""))):
            return "sha256"
    elif fix["type"] in ("dll_drop", "zip_extract"):
        return "url"
    return None


def resolve_fix(fix, library):
    if "use" in fix:
        base = dict(library.get(fix["use"]) or {})
        base.setdefault("id", fix["use"])
        base.update({k: v for k, v in fix.items() if k != "use"})
        return base
    return dict(fix)


def game_fixes(row, db):
    """Запис бази для гри: за ключем каталогу або нормалізованою назвою (+ рік, якщо відомий)."""
    key, title, year = row.get("key"), norm_title(row.get("title")), str(row.get("year") or "")
    for g in db.get("games") or []:
        titles = {norm_title(t) for t in g.get("titles") or []}
        if key in (g.get("keys") or []) or (title and title in titles and (not year or not g.get("year") or str(g["year"]) == year)):
            fixes = []
            for f in g.get("fixes") or []:
                f = resolve_fix(f, db.get("library") or {})
                bad = fix_problem(f)
                if bad:
                    log.warning("OldGames fixes.json: %s/%s — некоректне поле %s", g.get("id"), f.get("id"), bad)
                else:
                    fixes.append(f)
            return dict(entry=g, fixes=fixes, info=[i for i in g.get("info") or [] if str(i.get("url", "")).startswith("https://")])
    return None


class FixRedirect(HTTPRedirectHandler):
    def redirect_request(self, r, f, c, m, h, u):
        if urlsplit(u).scheme != "https" or urlsplit(u).hostname not in FIX_HOSTS:
            raise ValueError("Фікс переспрямовано на невідомий хост")
        return super().redirect_request(r, f, c, m, h, u)


def sha256_file(path):
    h = hashlib.sha256()
    with os.fdopen(open_nofollow(path), "rb") as f:
        while block := f.read(MIB):
            h.update(block)
    return h.hexdigest()


def fetch_fix_file(url, sha256, stop=None):
    """Файл фіксу з дозволеного хоста; sha256 обов'язковий; кеш ROOT/cache/fixes/<sha256> (без symlink, унікальний tmp)."""
    if urlsplit(url).scheme != "https" or urlsplit(url).hostname not in FIX_HOSTS:
        raise ValueError("Джерело фіксу не дозволене")
    if not re.fullmatch(r"[0-9a-f]{64}", sha256 or ""):
        raise ValueError("Для фіксу немає контрольної суми")
    folder = plugin_dir("cache", "fixes")
    folder.mkdir(parents=True, exist_ok=True)
    plugin_dir("cache", "fixes")
    cache = folder/sha256
    if cache.is_symlink():
        cache.unlink()
    elif cache.is_file():
        try:
            if sha256_file(cache) == sha256:
                return cache
        except (OSError, ValueError):
            pass
    fd, tmp = tempfile.mkstemp(dir=cache.parent, prefix=".dl-", suffix=".tmp")
    h = hashlib.sha256()
    req = Request(url, headers={"User-Agent": f"OldGames-Decky/{VERSION} (github.com/olliolliolli/oldgames)"})
    try:
        with os.fdopen(fd, "wb") as w, build_opener(FixRedirect, HTTPSHandler(context=tls_context())).open(req, timeout=60) as f:
            size = 0
            while block := f.read(MIB):
                if stop is not None and stop.is_set():
                    raise Stop("Скасовано")
                size += len(block)
                if size > FIX_LIMIT:
                    raise ValueError("Файл фіксу завеликий")
                h.update(block)
                w.write(block)
        if h.hexdigest() != sha256:
            raise ValueError("Контрольна сума файлу фіксу не збігається — завантаження відхилено")
        os.replace(tmp, cache)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return cache


def ini_update(path, section, key, value):
    """Встановити (value=None — видалити) ключ у INI, зберігаючи решту файлу. Повертає старе значення або None."""
    path = Path(path)
    raw = path.read_bytes().decode("latin-1") if path.exists() else ""
    nl = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.splitlines()
    want = section.lower() if section else None
    cur, old, idx, sec_line, sec_end = None, None, None, None, None
    for i, line in enumerate(lines):
        m = re.match(r"\s*\[(.+?)\]\s*$", line)
        if m:
            if want is not None and cur == want and sec_end is None:
                sec_end = i
            cur = m[1].strip().lower()
            if cur == want:
                sec_line = i
            continue
        if cur == want:
            km = re.match(r"\s*([^=;#\[]+?)\s*=\s*(.*?)\s*$", line)
            if km and km[1].lower() == key.lower():
                idx, old = i, km[2]
                break
    if value is None:
        if idx is not None:
            del lines[idx]
    elif idx is not None:
        lines[idx] = f"{key}={value}"
    elif want is None:
        first = next((i for i, l in enumerate(lines) if re.match(r"\s*\[", l)), len(lines))
        lines.insert(first, f"{key}={value}")
    elif sec_line is None:
        lines += ([""] if lines and lines[-1].strip() else []) + [f"[{section}]", f"{key}={value}"]
    else:
        lines.insert(sec_end if sec_end is not None else len(lines), f"{key}={value}")
    path.write_bytes((nl.join(lines)+(nl if lines else "")).encode("latin-1", "replace"))
    return old


FIX_ZIP_LIMIT = 512*MIB      # MEDIUM-03: розпакований обсяг ZIP фіксу
FIX_ZIP_ENTRIES = 10000


def fix_backup_dir(key, fid):
    """HIGH-01: бекапи фіксів — у теці плагіна ROOT/backups/<key>/<fix>/, не в теці гри."""
    check_key(key)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", fid or ""):
        raise ValueError("Некоректний фікс")
    return plugin_dir("backups", key, fid)


def _fix_target(folder, base, sub):
    """Ціль фіксу: всередині теки гри, жоден компонент від теки гри до цілі — не symlink."""
    folder = Path(folder)
    p = Path(base).joinpath(*safe_name(sub, "фіксі"))
    try:
        rel = p.relative_to(folder)
    except ValueError:
        raise ValueError("Фікс виходить за межі теки гри")
    if not rel.parts:
        raise ValueError("Фікс виходить за межі теки гри")
    no_symlinks(p, folder)
    if not p.resolve().is_relative_to(folder.resolve()):
        raise ValueError("Фікс виходить за межі теки гри")
    return p


def _manifest_target(folder, rel):
    """Шлях з маніфесту → ціль у теці гри з тими самими перевірками (маніфесту не довіряємо)."""
    return _fix_target(folder, folder, rel)


def _rel(folder, p):
    return str(Path(p).relative_to(folder)).replace("\\", "/")


def _write_file(dst, data):
    fd = open_nofollow(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def _read_file(src, limit=FIX_LIMIT):
    with os.fdopen(open_nofollow(src), "rb") as f:
        data = f.read(limit+1)
    if len(data) > limit:
        raise ValueError("Файл завеликий")
    return data


def fix_apply(folder, row, fix, fetch=None, stop=None):
    """Застосувати фікс: бекап і маніфест у ROOT/backups/<key>/<id>/ (оновлюється після кожного кроку); збій — повний відкат."""
    folder = Path(folder)
    fid = fix["id"]
    bad = fix_problem(fix)
    if bad:
        raise ValueError(f"Некоректний запис фіксу ({bad})")
    key = check_key(row.get("key", ""))
    exe = row.get("exe") or ""
    if not exe or not valid_exe(folder, exe):
        raise ValueError("Файл запуску гри не визначено")
    base = folder.joinpath(*safe_name(exe)).parent
    bdir = fix_backup_dir(key, fid)
    if bdir.exists() or bdir.is_symlink():
        if (row.get("fixes") or {}).get(fid, {}).get("status") == "applied":
            raise ValueError("Фікс уже застосовано")
        shutil.rmtree(bdir, ignore_errors=True) if not bdir.is_symlink() else bdir.unlink()
    m = dict(id=fid, key=key, name=fix.get("name", fid), type=fix["type"], ts=int(time.time()), complete=False,
             added=[], replaced=[], dirs=[], ini=[], env={}, envtokens={}, launch=None)

    def save_manifest():
        write_atomic(bdir/"manifest.json", json.dumps(m, ensure_ascii=False, indent=1).encode("utf8"))

    def put(dst, data):
        if dst.is_symlink() or dst.is_dir():
            raise ValueError("Фікс не може замінити посилання або теку")
        r = _rel(folder, dst)
        missing = []
        d = dst.parent
        while not d.exists() and d != folder:
            missing.append(d)
            d = d.parent
        for d in reversed(missing):
            d.mkdir()
            m["dirs"].append(_rel(folder, d))
        no_symlinks(dst, folder)
        if dst.exists():
            if r not in m["replaced"]:
                keep = bdir.joinpath("files", *safe_name(r))
                keep.parent.mkdir(parents=True, exist_ok=True)
                _write_file(keep, _read_file(dst, 2*FIX_LIMIT))
                m["replaced"].append(r)
        elif r not in m["added"]:
            m["added"].append(r)
        save_manifest()                 # MEDIUM-04: маніфест до зміни файлу
        _write_file(dst, data)
    try:
        bdir.mkdir(parents=True, exist_ok=True)
        save_manifest()
        blob = (fetch or fetch_fix_file)(fix["url"], fix["sha256"], stop) if fix.get("url") else None
        dest = fix.get("dest") or "."
        if fix["type"] == "dll_drop":
            data = _read_file(blob)
            for f in fix.get("files") or [{"to": Path(urlsplit(fix["url"]).path).name}]:
                put(_fix_target(folder, base, dest+"/"+f["to"]), data)
        elif fix["type"] == "zip_extract":
            with zipfile.ZipFile(blob) as z:
                infos = z.infolist()
                if len(infos) > FIX_ZIP_ENTRIES or sum(i.file_size for i in infos) > FIX_ZIP_LIMIT:
                    raise ValueError("Архів фіксу завеликий")
                mapping = fix.get("files") or "*"
                for info in infos:
                    if (info.external_attr >> 16) & 0o170000 == 0o120000:
                        raise ValueError("Архів фіксу містить символьні посилання")
                    parts = safe_name(info.filename, "архіві фіксу")
                    if not parts or info.is_dir():
                        continue
                    name = "/".join(parts)
                    if mapping == "*":
                        to = dest+"/"+name
                    else:
                        hit = next((x for x in mapping if x["from"].replace("\\", "/").lower() == name.lower()), None)
                        if not hit:
                            continue
                        to = dest+"/"+hit["to"]
                    with z.open(info) as zf:
                        data = zf.read(FIX_LIMIT+1)
                    if len(data) > FIX_LIMIT:
                        raise ValueError("Файл в архіві фіксу завеликий")
                    put(_fix_target(folder, base, to), data)
                if mapping != "*":
                    have = {"/".join(safe_name(i.filename)).lower() for i in infos if not i.is_dir()}
                    lost = [x["from"] for x in mapping if x["from"].replace("\\", "/").lower() not in have]
                    if lost:
                        raise ValueError("В архіві фіксу немає: "+", ".join(lost))
        for item in fix.get("ini") or []:
            p = _fix_target(folder, base, item["file"])
            if not p.is_file() and not item.get("create"):
                raise ValueError(f"Немає файлу налаштувань {item['file']}")
            m["ini"].append(dict(file=_rel(folder, p), section=item.get("section"), key=item["key"], old=None, pending=True))
            save_manifest()
            m["ini"][-1]["old"] = ini_update(p, item.get("section"), item["key"], str(item["value"]))
            m["ini"][-1].pop("pending")
            save_manifest()
        env_add = parse_env(fix.get("env") or {})
        if env_add:
            launch = row.setdefault("launch", {})
            env = dict(launch.get("env") or {})
            for k, v in env_add.items():
                if k == "WINEDLLOVERRIDES":
                    have = [t for t in env.get(k, "").split(";") if t]
                    new = [t for t in v.split(";") if t and t not in have]
                    env[k] = ";".join(have+new)
                    m["envtokens"][k] = new
                else:
                    m["env"][k] = env.get(k)
                    env[k] = v
            launch["env"] = parse_env(env)
        if fix.get("launch"):
            target = _fix_target(folder, base, fix["launch"]["exe"])
            if not target.is_file():
                raise ValueError("Файл запуску фіксу не знайдено")
            launch = row.setdefault("launch", {})
            parse_args(fix["launch"].get("args", ""))
            m["launch"] = dict(exe=row.get("exe", ""), args=launch.get("args", ""), new=_rel(folder, target))
            row["exe"] = _rel(folder, target)
            launch["args"] = fix["launch"].get("args", "")
        m["complete"] = True
        save_manifest()
    except BaseException:
        _fix_undo(folder, row, m, bdir)
        shutil.rmtree(bdir, ignore_errors=True)
        raise
    row.setdefault("fixes", {})[fid] = dict(status="applied", name=m["name"], ts=m["ts"])
    return m


def _fix_undo(folder, row, m, bdir):
    """Відкат за маніфестом: кожен шлях перевіряється заново (у межах гри, без symlink); копії — лише з bdir плагіна."""
    folder = Path(folder)
    lt = m.get("launch")
    launch = row.setdefault("launch", {})
    if isinstance(lt, dict) and row.get("exe") == lt.get("new"):
        old = lt.get("exe", "")
        row["exe"] = old if (not old or valid_exe(folder, old)) else row.get("exe")
        launch["args"] = str(lt.get("args", ""))
    env = dict(launch.get("env") or {})
    for k, old in (m.get("env") or {}).items():
        if old is None:
            env.pop(k, None)
        else:
            env[k] = old
    for k, toks in (m.get("envtokens") or {}).items():
        left = [t for t in env.get(k, "").split(";") if t and t not in toks]
        if left:
            env[k] = ";".join(left)
        else:
            env.pop(k, None)
    try:
        launch["env"] = parse_env(env)
    except ValueError:
        launch["env"] = {}
    errors = []
    for item in reversed(m.get("ini") or []):
        try:
            p = _manifest_target(folder, item["file"])
            if p.is_file() and not p.is_symlink() and not item.get("pending"):
                ini_update(p, item.get("section"), str(item["key"]), item.get("old"))
        except (ValueError, OSError, KeyError) as e:
            errors.append(str(e))
    for r in m.get("added") or []:
        try:
            p = _manifest_target(folder, r)
            if p.is_file() and not p.is_symlink():
                p.unlink()
        except (ValueError, OSError) as e:
            errors.append(str(e))
    for r in m.get("replaced") or []:
        try:
            keep = bdir.joinpath("files", *safe_name(r))
            p = _manifest_target(folder, r)
            if keep.is_file() and not keep.is_symlink() and not p.is_symlink():
                _write_file(p, _read_file(keep, 2*FIX_LIMIT))
        except (ValueError, OSError) as e:
            errors.append(str(e))
    for r in sorted(m.get("dirs") or [], key=len, reverse=True):
        try:
            d = _manifest_target(folder, r)
            if d.is_dir() and not d.is_symlink():
                d.rmdir()
        except (ValueError, OSError):
            pass
    if errors:
        log.warning("OldGames fix undo: %s", "; ".join(errors[:5]))
    return errors


def fix_revert(folder, row, fid):
    """Скасувати застосований фікс: лише зі статусом applied у бібліотеці й маніфестом цієї гри й цього фіксу."""
    folder = Path(folder)
    key = check_key(row.get("key", ""))
    bdir = fix_backup_dir(key, fid)
    if (row.get("fixes") or {}).get(fid, {}).get("status") != "applied":
        raise ValueError("Фікс не застосовано")
    mf = bdir/"manifest.json"
    if bdir.is_symlink() or not mf.is_file() or mf.is_symlink():
        row.get("fixes", {}).pop(fid, None)
        raise ValueError("Бекап фіксу не знайдено")
    m = json.loads(_read_file(mf, 4*MIB).decode("utf8"))
    if m.get("id") != fid or m.get("key") != key:
        raise ValueError("Маніфест фіксу не відповідає грі")
    errors = _fix_undo(folder, row, m, bdir)
    if errors:
        raise ValueError("Фікс скасовано не повністю: "+errors[0])
    shutil.rmtree(bdir)
    try:
        bdir.parent.rmdir()
    except OSError:
        pass
    row.get("fixes", {}).pop(fid, None)
    return m


# PCGamingWiki: лише відкритий api.php (пошук + вікітекст), ≤1 запит/с, кеш 14 днів, атрибуція CC BY-NC-SA
PCGW_API = "https://www.pcgamingwiki.com/w/api.php"
PCGW_UA = "OldGames-Decky (github.com/olliolliolli/oldgames)"
PCGW_ATTRIBUTION = "Дані: PCGamingWiki (CC BY-NC-SA)"
_pcgw_lock = threading.Lock()
_pcgw_last = [0.0]


def pcgw_get(params):
    from urllib.parse import urlencode
    with _pcgw_lock:
        wait = 1.0-(time.monotonic()-_pcgw_last[0])
        if wait > 0:
            time.sleep(wait)
        try:
            req = Request(PCGW_API+"?"+urlencode(dict(params, format="json", formatversion="2")), headers={"User-Agent": PCGW_UA})
            with build_opener(HTTPSHandler(context=tls_context())).open(req, timeout=15) as f:
                data = f.read(4000000)
        finally:
            _pcgw_last[0] = time.monotonic()
    return json.loads(data.decode("utf8"))


def wiki_template(text, name):
    """Параметри шаблону {{Name …}} верхнього рівня (з урахуванням вкладених {{ }} і [[ ]])."""
    m = re.search(r"\{\{\s*"+re.escape(name)+r"\s*(?=[|\n}])", text, re.I)
    if not m:
        return None
    i, depth, start = m.start(), 0, m.end()
    while i < len(text):
        if text.startswith("{{", i):
            depth += 1
            i += 2
        elif text.startswith("}}", i):
            depth -= 1
            i += 2
            if depth == 0:
                break
        else:
            i += 1
    body = text[start:i-2]
    params, cur, d = [], "", 0
    j = 0
    while j < len(body):
        two = body[j:j+2]
        if two in ("{{", "[["):
            d += 1
            cur += two
            j += 2
            continue
        if two in ("}}", "]]"):
            d -= 1
            cur += two
            j += 2
            continue
        if body[j] == "|" and d == 0:
            params.append(cur)
            cur = ""
        else:
            cur += body[j]
        j += 1
    params.append(cur)
    out = {}
    for p in params:
        if "=" in p:
            k, v = p.split("=", 1)
            out[k.strip().lower()] = v.strip()
    return out


def wiki_clean(v):
    v = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", v or "", flags=re.S | re.I)
    for _ in range(5):
        v2 = re.sub(r"\{\{(?:file|code)\|([^{}|]*)[^{}]*\}\}", r"\1", v, flags=re.I)
        v2 = re.sub(r"\{\{[^{}]*\}\}", "", v2)
        if v2 == v:
            break
        v = v2
    v = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", v)
    v = re.sub(r"\[https?://\S+\s+([^\]]+)\]", r"\1", v)
    v = re.sub(r"<[^>]+>", "", v)
    return " ".join(unescape(v).split())


def pcgw_url(title):
    return "https://www.pcgamingwiki.com/wiki/"+quote(title.replace(" ", "_"), safe=":()_,'!&-")


VIDEO_KEYS = ("widescreen resolution", "ultrawidescreen", "4k ultra hd", "fov", "windowed", "borderless windowed", "vsync", "60 fps", "120 fps", "hdr")


def parse_pcgw(text, title):
    video = wiki_template(text, "Video") or {}
    api = wiki_template(text, "API") or {}
    out = dict(found=True, title=title, url=pcgw_url(title), attribution=PCGW_ATTRIBUTION,
               video={k: wiki_clean(video.get(k, "")) for k in VIDEO_KEYS},
               fps_notes=wiki_clean(video.get("120 fps notes", ""))[:200],
               api=dict(direct3d=wiki_clean(api.get("direct3d versions", "")), directdraw=wiki_clean(api.get("directdraw versions", "")),
                        opengl=wiki_clean(api.get("opengl versions", "")), glide=wiki_clean(api.get("glide versions", "")),
                        vulkan=wiki_clean(api.get("vulkan versions", "")), win32=wiki_clean(api.get("windows 32-bit exe", "")),
                        win64=wiki_clean(api.get("windows 64-bit exe", ""))),
               engines=[e.strip() for e in re.findall(r"\{\{Infobox game/row/engine\|([^}|]+)", text)][:3])
    return out


def pcgw_lookup(title, page_title=None, get=pcgw_get):
    want = norm_title(title)
    page = page_title
    if not page:
        hits = [h.get("title", "") for h in (get(dict(action="query", list="search", srsearch=title, srlimit=8)).get("query") or {}).get("search") or []]
        page = next((h for h in hits if norm_title(h) == want), None) or next((h for h in hits if norm_title(h).startswith(want)), None)
    if not page:
        return dict(found=False, attribution=PCGW_ATTRIBUTION)
    d = get(dict(action="query", prop="revisions", rvprop="content", rvslots="main", titles=page, redirects=1))
    pages = (d.get("query") or {}).get("pages") or []
    if not pages or pages[0].get("missing") or not pages[0].get("revisions"):
        return dict(found=False, attribution=PCGW_ATTRIBUTION)
    p = pages[0]
    return parse_pcgw(p["revisions"][0]["slots"]["main"]["content"], p["title"])


def pcgw_cached(title, page_title=None, get=pcgw_get, now=None):
    now = now or time.time()
    cache = plugin_dir("cache", "pcgw", hashlib.sha1(norm_title(page_title or title).encode()).hexdigest()+".json")
    try:
        hit = json.loads(cache.read_text("utf8"))
        ttl = 14*86400 if hit["data"].get("found") else 86400
        if now-hit["ts"] < ttl:
            return hit["data"]
    except (OSError, ValueError, KeyError):
        pass
    data = pcgw_lookup(title, page_title, get)
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(ts=now, data=data), ensure_ascii=False), "utf8")
    tmp.replace(cache)
    return data


# ---------------------------------------------------------------- плагін

DB_LOCK = threading.RLock()


def load_db():
    for path in (DB, DB.with_name("library.json.bak")):
        try:
            data = json.loads(path.read_text("utf8"))
            if isinstance(data, dict) and isinstance(data.get("games", {}), dict):
                if path != DB:
                    log.warning("OldGames: library.json пошкоджено — відновлено з резервної копії")
                return data
        except (OSError, ValueError):
            continue
    return {"default": "", "games": {}}


class Plugin:
    def __init__(self):
        self.locks = set()
        self.bg = set()
        self.job = None
        self.task = None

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
        self.locks = set()
        self.db = load_db()
        self.db.setdefault("games", {})
        self.db.setdefault("default", "")
        try:
            await asyncio.to_thread(self._startup)
        except Exception as e:
            log.error("OldGames startup: %r", e)
        log.info("OldGames %s: %d ігор, MEGA: %s", VERSION, len(self.db["games"]), mega_ready())
        self.preview = asyncio.create_task(self._preview())

    def _startup(self):
        safe()
        ROOT.mkdir(parents=True, exist_ok=True)
        # самодостатній скрипт запуску: копія main.py поза текою плагіна
        me = Path(__file__).read_bytes()
        if RUNNER.is_symlink() or not RUNNER.exists() or RUNNER.read_bytes() != me:
            if RUNNER.is_symlink():
                RUNNER.unlink()                    # аудит 0.10.0 (MEDIUM): чужий symlink на місці runner не переписуємо
            write_atomic(RUNNER, me)               # унікальний тимчасовий файл, без передбачуваного .tmp
        try:
            if migrate_legacy_tools():
                log.info("OldGames: tools перенесено в %s", plugin_path("tools"))
        except OSError as e:
            log.warning("OldGames tools migrate: %r", e)
        changed = False
        for k, row in list(self.db["games"].items()):
            try:
                check_key(k)
                folder = game_dir(row, k, marker=False)
                rel = row.get("exe") or row.get("installer") or ""
                if not owned(folder, k) and row.get("key", k) == k and rel and valid_exe(folder, rel):
                    write_marker(folder, k)   # ігри, встановлені до 0.10.0
                    log.info("OldGames marker %s", k)
            except (ValueError, OSError):
                continue
            try:
                if migrate_row(row, folder):
                    changed = True
                    log.info("OldGames migrate %s → %s", k, row.get("state"))
            except Exception as e:
                log.warning("OldGames migrate %s: %r", k, e)
            script = ROOT/f"play-{k}"
            if script.is_file() and not script.is_symlink() and script.read_text() != play_script(k):
                write_atomic(script, play_script(k).encode())
                script.chmod(0o700)
        if changed:
            self.save()
        # лише власні тимчасові теки (<носій>/Games/OldGames/.tmp/* з маркером), старші за годину (HIGH-01)
        for key in drives():
            try:
                clean_tmp(drive(key))
            except (OSError, ValueError):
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
        with DB_LOCK:
            ROOT.mkdir(parents=True, exist_ok=True)
            no_symlinks(ROOT, HOME)
            data = json.dumps(self.db, ensure_ascii=False)
            fd, tmp = tempfile.mkstemp(dir=ROOT, prefix=".library-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf8") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                if DB.is_file() and not DB.is_symlink():
                    write_atomic(DB.with_name("library.json.bak"), DB.read_bytes())
                os.replace(tmp, DB)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise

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
        mg = await self._cached("mega", 60, mega_ready)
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
            fav[key] = dict(row, zip=bool((self.downloads.get(key) or {}).get("win")))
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
                self.meta[key] = metadata(body)
                self.downloads[key] = parse_page_files(body)
            d = self.downloads[key]
            win = d["win"]
            if not win and not d["other"]:
                return None  # немає Windows-версії (DOS/Mac/консолі) — не показуємо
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
            self.downloads[k] = parse_page_files(body)
            self.items[k] = row
        d = self.downloads[k]
        return dict(win=[[w["uid"], w["display"], w.get("size", ""), parse_size(w.get("size")), len(w["parts"])] for w in d["win"]],
                    other=d["other"], docs=d["docs"], mega_big=MEGA_BIG)

    async def mirrors(self, uid):
        return await asyncio.to_thread(sources, uid)

    async def _unload(self):
        if self.task:
            self.task.stop.set()
        for t in [self.preview, self.job, *getattr(self, "bg", set())]:
            if t is None or t.done():
                continue
            if t is not self.job:
                t.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(t), 5)
            except BaseException:
                t.cancel()
                try:
                    await t
                except BaseException:
                    pass

    async def resume_task(self):
        """«Продовжити зараз» для паузи через ліміт MEGA."""
        if self.task and not self.task.finished:
            self.task.resume.set()
            return True
        return False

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
        self.bg = getattr(self, "bg", set())
        self.bg.add(ticker)
        ticker.add_done_callback(self.bg.discard)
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
            if task.created is not None and task.row and task.key not in self.db["games"]:
                # тека гри вже на місці — реєструємо, щоб її можна було довстановити або видалити
                self.db["games"][task.key] = dict(task.row, state=task.row.get("state") or "needs_exe")
                self.save()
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
        if k in self.locks:
            raise ValueError("Для цієї гри вже виконується інша операція")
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
        if filename and filename not in await asyncio.to_thread(local):
            raise ValueError("Архів не знайдено в ~/Downloads")
        row = {x: y for x, y in src.items() if x != "zip"}
        row["disk"] = disk
        self.db["disk"] = disk
        self.save()
        task = Task(k, row.get("title", k), ORDER if not filename else ORDER[1:])
        task.set(status="Підготовка…")
        self._start(task, self.prepare, row, uid, filename, preferred)

    def prepare(self, task, row, uid, filename, preferred):
        k = check_key(task.key)          # HIGH-02: лише перевірений ключ задачі
        row["key"] = k
        task.row = row
        root = drive(row["disk"])
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=tmp_root(root), prefix="og-") as temp:
            t = Path(temp)
            (t/TMP_MARKER).write_text(json.dumps(dict(key=k, pid=os.getpid(), ts=int(time.time()))), "utf8")
            if filename:
                task.set(status="Копіюю архів з ~/Downloads…")
                src = t/safe_file_name(filename)
                row["sha256_list"] = [copy_local(local().get(filename), src, task)]
                info = zip_inspect(src, row.get("title", ""))
                if not info["ok"]:
                    raise ValueError("Цей архів не схожий на гру: "+info["reason"])
                row.update(archive=filename, source="local", source_label="Імпорт ~/Downloads", archive_size=src.stat().st_size)
                name = filename
            else:
                task.begin("download", "Підключення…")
                found = parse_page_files(page(SITE+"game/"+k+"/"))["win"]
                names = {w["uid"]: w for w in found}
                if uid not in names and len(names) == 1:
                    uid = next(iter(names))           # 0.9.1: єдиний файл гри — беремо його (UI міг не встигнути вибрати)
                if uid not in names:
                    raise ValueError("Файл недоступний" if not names else "Виберіть файл гри у картці (їх кілька)")
                entry = names[uid]
                row["archive"] = entry["name"]
                dl = t/"dl"
                dl.mkdir()
                task.part_count = len(entry["parts"])
                labels, sums, paths = [], [], []
                for n, part in enumerate(entry["parts"]):
                    task.part_index = n
                    dst = dl/safe_file_name(part["name"])
                    labels.append(download(part["uid"], dst, task, preferred, parse_size(entry.get("size")) if len(entry["parts"]) == 1 else 0, key=k, root=root))
                    paths.append(dst)
                task.part_index, task.part_count = 0, 1
                task.source = " + ".join(dict.fromkeys(labels))
                task.set(status="Перевірка SHA-256…")
                sums = [sha256_file(x) for x in paths]
                row.update(source="site", source_label="oldgamesdownload.com · "+task.source, sha256_list=sums, archive_size=sum(x.stat().st_size for x in paths))
                src, name = paths[0], entry["name"]
            task.sha256 = (row.get("sha256_list") or [""])[0]
            task.source = task.source or row.get("source_label", "")
            task.begin("unpack", "Розпакування…")
            folder = t/"game"
            folder.mkdir()
            unpack_any(src, folder, task, name)
            write_marker(folder, k)
            guard(task, t)
            if (root/k).exists() or (root/k).is_symlink():
                raise ValueError("Папка вже існує")
            folder.rename(root/k)
            task.created = root/k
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
            return self._auto_fixes(task, row, folder)
        if info["kind"] != "installer":
            task.drop("install", "fixes")
            row.update(state="needs_exe")
            task.warning = "Не вдалося визначити файл запуску — виберіть EXE у картці гри"
            return row
        row.update(installer=info["installer"], tech=info["tech"], exe="", state="needs_install")
        if row.get("source") == "local":
            row["installer_sha256"] = sha256_file(Path(folder).joinpath(*safe_name(info["installer"])))
            row.pop("installer_confirmed", None)
            task.drop("install", "fixes")
            task.warning = "Архів з ~/Downloads містить інсталятор — він запуститься лише після вашого підтвердження (кнопка «Встановити гру»)"
            return row
        if not silent_capable(info["tech"]):
            task.drop("install", "fixes")
            task.warning = f"{TECH_NAMES.get(info['tech'], info['tech'])}: потрібне ручне встановлення (кнопка «Встановити вручну»)"
            return row
        return self._install(task, row, folder)

    def _install(self, task, row, folder):
        k = row["key"]
        task.begin("install", f"Встановлення ({TECH_NAMES.get(row.get('tech'), '')})…")
        try:
            with GameLock(folder):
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
            return self._auto_fixes(task, row, folder)
        if not task.warning:
            task.warning = "Інсталятор завершився, але гру не знайдено. Спробуйте «Встановити вручну»."
        task.drop("fixes")
        return row

    def _auto_fixes(self, task, row, folder):
        """Фікси з бази з auto=true — одразу після встановлення. Збій фіксу не ламає встановлення гри."""
        gf = game_fixes(row, load_fixdb())
        autos = [f for f in (gf or {}).get("fixes", []) if f.get("auto")]
        if not autos:
            task.drop("fixes")
            return row
        task.begin("fixes", "Фікси з бази OldGames…")
        failed = []
        try:
            lock = GameLock(folder).acquire()
        except ValueError as e:
            task.warning = f"Фікси не застосовано: {e}"
            return row
        for i, f in enumerate(autos):
            task.set(pct=i/len(autos), status="Фікс: "+f.get("name", f["id"]))
            try:
                fix_apply(folder, row, f, stop=task.stop)
                row["fixes"][f["id"]]["auto"] = True
                log.info("OldGames fix %s/%s applied", row["key"], f["id"])
            except Stop:
                raise
            except Exception as e:
                row.setdefault("fixes", {})[f["id"]] = dict(status="failed", name=f.get("name", f["id"]), error=str(e) or type(e).__name__, ts=int(time.time()), auto=True)
                failed.append(f.get("name", f["id"]))
                log.warning("OldGames fix %s/%s: %r", row["key"], f["id"], e)
        lock.release()
        task.set(pct=1)
        if failed:
            task.warning = "Гру встановлено, але не вдалося застосувати фікс: "+", ".join(failed)+". Деталі — у картці гри."
        return row

    def _silent_install(self, task, row, folder):
        k = row["key"]
        installer = installer_gate(folder, row)
        name, proton, fallback = pick_proton(row.get("version"), self.db.get("default"), tools())
        prefix = Path(folder)/"prefix"
        prefix.mkdir(exist_ok=True)
        pfx = prefix/"pfx"
        for d in (prefix, pfx):
            if d.is_symlink() or (d.exists() and not d.resolve().is_relative_to(Path(folder).resolve())):
                raise ValueError("Префікс Proton гри — символьне посилання або поза текою гри")
        cmd = [str(proton), "waitforexitandrun", *installer_command(row["tech"], installer, k, pfx/"drive_c")]
        env = clean_env()
        env.update(session_env())
        env.update(STEAM_COMPAT_DATA_PATH=str(prefix), STEAM_COMPAT_CLIENT_INSTALL_PATH=str(STEAM), STEAM_COMPAT_INSTALL_PATH=str(installer.parent), STEAM_COMPAT_APP_ID="0", SteamAppId="0")
        estimate = max(int(dir_size(installer.parent)*1.5), 50*MIB)
        watch = lambda: sum(dir_size(d) for d in [pfx/"drive_c/Games"] + [pfx/"drive_c"/n/c.name for n in ("Program Files", "Program Files (x86)") if (pfx/"drive_c"/n).is_dir() for c in (pfx/"drive_c"/n).iterdir() if c.name.lower() not in SYSTEM_DIRS and not c.name.lower().startswith("windows")] if d.is_dir())
        baseline = watch() if pfx.is_dir() else 0
        plugin_dir("logs").mkdir(parents=True, exist_ok=True)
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
                    kill_group(proc)
                    ws = wineserver(proton)
                    if ws:
                        subprocess.call([str(ws), "-k"], env=dict(env, WINEPREFIX=str(pfx)), timeout=30)
            ws = wineserver(proton)
            if ws:
                try:
                    subprocess.call([str(ws), "-w"], env=dict(env, WINEPREFIX=str(pfx)), timeout=300)
                except subprocess.TimeoutExpired:
                    subprocess.call([str(ws), "-k"], env=dict(env, WINEPREFIX=str(pfx)), timeout=30)
                    raise ValueError("процеси інсталятора не завершились за 5 хв — примусово зупинено")
        if proc.returncode:
            raise ValueError(f"код виходу {proc.returncode}")

    async def install_game(self, k, mode="auto", confirm=""):
        """needs_install → тиха установка в задачі або ручний режим (вікно інсталятора через ярлик Steam).
        Для архіву з ~/Downloads — лише після підтвердження: confirm має дорівнювати SHA-256 архіву."""
        safe()
        row = self._row(k)
        if self.job:
            raise ValueError("Триває інша задача")
        if k in self.locks:
            raise ValueError("Для цієї гри вже виконується інша операція")
        if row.get("state") != "needs_install" or not row.get("installer"):
            raise ValueError("Гра не потребує встановлення")
        if row.get("source") == "local":
            if not confirm or confirm != (row.get("sha256_list") or [""])[0]:
                raise ValueError("Підтвердіть запуск інсталятора з локального архіву")
            row["installer_confirmed"] = confirm
            self.save()
        folder = game_dir(row, k)
        await asyncio.to_thread(installer_gate, folder, row)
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

    async def ack_installer(self):
        """Користувач прочитав попередження: інсталятори старих ігор виконують код у префіксі Proton."""
        self.db["installer_ack"] = int(time.time())
        self.save()
        return True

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
        cache = plugin_dir("cache", "img")/(hashlib.sha1(url.encode()).hexdigest()+Path(urlsplit(url).path).suffix)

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
        no_symlinks(ROOT, HOME)
        write_atomic(script, play_script(k).encode())
        script.chmod(0o700)
        return script

    async def shortcut_info(self, k):
        """Шлях для ярлика Steam без зміни exe (для sync); owned — чи підтверджує shortcuts.vdf, що AppID наш."""
        row = self._row(k)
        script = self._script(k)
        appid = row.get("appid", 0)
        owned_ = None
        if appid:
            vdfs = [v for v in (STEAM/"userdata").glob("*/config/shortcuts.vdf") if v.is_file()]
            if vdfs:
                owned_ = await asyncio.to_thread(shortcut_owner, appid, k) is not None
        return dict(path=str(script), dir=str(ROOT), appid=appid, owned=owned_)

    async def shortcut_reset(self, k):
        """AppID у бібліотеці не належить ярлику OldGames цієї гри — забути його (створиться новий ярлик)."""
        row = self._row(k)
        for x in ("appid", "artwork", "artRevision", "shortcut_exe"):
            row.pop(x, None)
        self.save()
        return True

    async def launch(self, k, exe):
        safe()
        check_key(k)
        row = self._row(k)
        if k in self.locks or (self.job and self.task and self.task.key == k and not self.task.finished):
            raise ValueError("З грою виконується інша операція — зачекайте")
        folder = game_dir(row, k)
        GameLock(folder, exclusive=False).acquire().release()
        if exe:
            if exe not in await self.programs(k) and not valid_exe(folder, exe):
                raise ValueError("EXE не знайдено")
            if is_installer(folder.joinpath(*safe_name(exe))):
                # інсталятор не запам'ятовуємо як гру; для локального архіву — нове підтвердження (HIGH-05)
                if exe != row.get("installer"):
                    row.pop("installer_confirmed", None)
                    if row.get("source") == "local":
                        row["installer_sha256"] = await asyncio.to_thread(sha256_file, folder.joinpath(*safe_name(exe)))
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
        row = self._row(k)
        row["appid"] = int(appid)
        row["shortcut_exe"] = str(ROOT/f"play-{k}")
        self.save()

    async def collection(self, cid=""):
        """Запам'ятати id колекції Steam «OldGames» (створює фронтенд)."""
        if cid and not re.fullmatch(r"[\w*+=/-]{1,64}", cid):
            raise ValueError("ID колекції")
        self.db["collection"] = cid
        self.save()

    # ------------------------------------------------------------ фікси і PCGamingWiki

    def _fix_lookup(self, row):
        gf = game_fixes(row, load_fixdb()) or dict(fixes=[], info=[], entry={})
        return gf, {f["id"]: f for f in gf["fixes"]}

    def _fix_public(self, f):
        return {x: f.get(x) for x in ("id", "name", "desc", "note", "type", "auto", "source", "license", "version")}

    async def fixes(self, k):
        row = self._row(k)
        gf, by = self._fix_lookup(row)
        state = row.get("fixes") or {}
        applied = [dict(self._fix_public(by.get(fid, {"id": fid})), **{x: st.get(x) for x in ("status", "error", "ts", "auto")}, name=st.get("name") or fid) for fid, st in state.items()]
        available = [self._fix_public(f) for f in gf["fixes"] if f["id"] not in state]
        return dict(matched=bool(gf.get("entry")), applied=applied, available=available, info=gf["info"], ready=row.get("state") == "ready" and bool(row.get("exe")))

    async def apply_fix(self, k, fid):
        safe()
        row = self._row(k)
        self._lock(k)
        try:
            return await self._apply_fix(k, row, fid)
        finally:
            self.locks.discard(k)

    async def _apply_fix(self, k, row, fid):
        folder = game_dir(row, k)
        _, by = self._fix_lookup(row)
        fix = by.get(fid)
        if not fix:
            raise ValueError("Фікс не знайдено в базі")
        if (row.get("fixes") or {}).get(fid, {}).get("status") == "failed":
            row["fixes"].pop(fid, None)

        def work():
            with GameLock(folder):
                if game_running(folder):
                    raise ValueError("Гра запущена — закрийте її")
                return fix_apply(folder, row, fix)
        try:
            await asyncio.to_thread(work)
        except Exception as e:
            row.setdefault("fixes", {})[fid] = dict(status="failed", name=fix.get("name", fid), error=str(e) or type(e).__name__, ts=int(time.time()))
            self.save()
            raise ValueError(f"Фікс не застосовано: {e}")
        self.save()
        await emit("og_state")
        return row["fixes"][fid]

    async def revert_fix(self, k, fid):
        safe()
        row = self._row(k)
        self._lock(k)
        try:
            return await self._revert_fix(k, row, fid)
        finally:
            self.locks.discard(k)

    async def _revert_fix(self, k, row, fid):
        folder = game_dir(row, k)
        if (row.get("fixes") or {}).get(fid, {}).get("status") == "failed":
            row["fixes"].pop(fid, None)
            self.save()
            return True
        def work():
            with GameLock(folder):
                if game_running(folder):
                    raise ValueError("Гра запущена — закрийте її")
                return fix_revert(folder, row, fid)
        try:
            await asyncio.to_thread(work)
        finally:
            self.save()
        await emit("og_state")
        return True

    async def pcgw_info(self, k):
        row = self.db["games"].get(k) or self.items.get(k) or self.db.get("favorites", {}).get(k)
        if not row:
            raise ValueError("Повторіть пошук гри")
        gf = game_fixes(row, load_fixdb())
        page_title = ((gf or {}).get("entry") or {}).get("pcgw")
        try:
            return await asyncio.to_thread(pcgw_cached, row.get("title", ""), page_title)
        except Exception as e:
            raise ValueError("PCGamingWiki недоступна: "+update_error(e))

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
                        steam_owned=bool(row.get("appid")) and shortcut_owner(row.get("appid"), k) is not None,
                        running=running, saves=saves, busy=bool(self.job and self.task and self.task.key == k),
                        warning="Збереження ігор зазвичай лежать у префіксі Proton (drive_c/users/steamuser) або в теці гри — вони будуть видалені.")
        return await asyncio.to_thread(build)

    def _lock(self, k):
        if (self.job and self.task and self.task.key == k) or k in self.locks:
            raise ValueError("Для цієї гри вже виконується інша операція")
        self.locks.add(k)

    async def uninstall(self, k, keep_saves=False, force=False):
        safe()
        check_key(k)
        row = self._row(k)
        self._lock(k)
        try:
            return await self._uninstall(k, row, keep_saves, force)
        finally:
            self.locks.discard(k)

    async def _uninstall(self, k, row, keep_saves, force):

        def work():
            folder = None
            try:
                folder = game_dir(row, k)
            except ValueError:
                d = Path(drive(row.get("disk", "internal")))/k
                if d.exists() or d.is_symlink():
                    raise  # тека існує, але не наша (симлінк, поза коренем, без маркера) — нічого не чіпаємо
            lock = GameLock(folder).acquire() if folder is not None else None
            try:
                return removal(folder, lock)
            finally:
                if lock is not None:
                    lock.release()

        def removal(folder, lock):
            if folder is not None and game_running(folder):
                raise ValueError("Гра ще запущена. Закрийте її й повторіть.")
            backup = ""
            if keep_saves and folder is not None:
                backup, count = backup_saves(folder, k)
                if not count and not force:
                    raise ValueError("NO_SAVES: збережень не знайдено — видалити без копії?")
            plan = removal_plan(row, k)
            freed = sum(i["size"] for i in plan)
            if folder is not None and game_running(folder):
                raise ValueError("Гра ще запущена. Закрийте її й повторіть.")
            steam = False
            for item in plan:
                p = Path(item["path"])
                if p.is_symlink():
                    continue
                if item["kind"] == "game":
                    shutil.rmtree(game_dir(row, k))
                elif item["kind"] == "dir":
                    if p.is_dir() and p.parent.name == "shadercache" and p.name == str(row.get("appid")):
                        shutil.rmtree(p)
                elif item["kind"] == "pdir":
                    if p == plugin_dir("backups", k) and p.is_dir():
                        shutil.rmtree(p)
                else:
                    p.unlink(missing_ok=True)
                steam = steam or item["label"] in ("Обкладинка Steam", "Кеш шейдерів")
            logs = plugin_dir("logs")
            if logs.is_dir():
                for log_file in logs.glob(f"{k}-*.log"):
                    if not log_file.is_symlink():
                        log_file.unlink(missing_ok=True)
            owner = shortcut_owner(row.get("appid"), k) if row.get("appid") else None
            return freed, backup, owner is not None
        try:
            freed, backup, steam_owned = await asyncio.to_thread(work)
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
        log.info("OldGames uninstalled %s, %.1f МіБ (ярлик Steam підтверджено: %s)", k, freed/MIB, steam_owned)
        await emit("og_state")
        return dict(freed=freed, saves=backup, steam_owned=steam_owned)


if __name__ == "__main__":
    sys.exit(run_main(sys.argv[1:]))
