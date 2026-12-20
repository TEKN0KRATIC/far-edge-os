#!/usr/bin/env python3
"""faredge console: the home page, status, the catalogue, and the actions behind them.

There are no passwords. Anyone who can reach the box on its network may read, add, remove
and download: being on the network is the permission (the hotspot's Wi-Fi password, where
there is one, is what grants it). What protects the box instead: every request that acts
must carry a header that a page on another site cannot send, every value is checked against
a strict pattern before it reaches a command, and actions are limited in number for everyone
together.
"""
import fcntl, hashlib, ipaddress, json, os, re, shlex, shutil, subprocess, threading, time
import http.client, urllib.error, urllib.request
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

# Every path can be overridden from the environment, which is how the tests run it.
STATE = os.environ.get("FAREDGE_STATE_DIR", "/var/lib/faredge")
HISTORY = os.environ.get("FAREDGE_HISTORY", "/var/log/faredge-updates.log")
LOCK_FILE = os.environ.get("FAREDGE_LOCK_FILE", "/run/faredge.flock")
LOCK_INFO = LOCK_FILE + ".info"
ZIM_DIR = os.environ.get("ZIM_DIR", "/srv/zim")
# Where to listen. Only this machine by default: the proxy in front adds HTTPS and is what the network reaches.
LISTEN_HOST, _, LISTEN_PORT = os.environ.get("ADMIN_LISTEN", "127.0.0.1:8082").rpartition(":")
# The command that performs an action; "sudo -n faredge" on a real box.
DEFAULT_CMD = "sudo -n /usr/local/sbin/faredge"
CMD = shlex.split(os.environ.get("FAREDGE_CMD") or DEFAULT_CMD)
ACTIONS = ("update", "pause", "resume")
LIST_ACTIONS = ("add", "remove")
# One entry of the content list: "<folder>/<file name without its date>". The installer checks it again.
ENTRY = re.compile(r"^[A-Za-z0-9_-]+/[A-Za-z0-9][A-Za-z0-9._-]*$")
# Kiwix's public catalogue of what can be downloaded. Read on demand, while the box has internet.
CATALOG = os.environ.get("KIWIX_CATALOG", "https://opds.library.kiwix.org").rstrip("/")
CACHE_DIR = os.environ.get("CACHE_DIRECTORY", "")      # set by systemd (CacheDirectory=); empty = keep copies in memory only
PAGE_SIZE = 40
CACHE_SECONDS = 600
MAX_FEED = 4 * 1024 * 1024


def read_version():
    """The release this copy came from: the VERSION file one folder above admin/."""
    try:
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "VERSION")) as f:
            return f.readline().strip() or "unknown"
    except OSError:
        return "unknown"


VERSION = read_version()
# How this box was installed; the installer passes these to the service. Shown on the page, nothing more.
MODE = {"content": os.environ.get("CONTENT", "sample"), "hotspot": os.environ.get("HOTSPOT", "1"),
        "tls": os.environ.get("TLS", "off"), "upstream": os.environ.get("UPSTREAM", ""),
        "ask": os.environ.get("ASK", "0")}


def read(name):
    try:
        with open(os.path.join(STATE, name)) as f:
            return f.read().strip()
    except OSError:
        return ""


def lock_holder():
    """What is running right now ("update" or "install"), or "" if nothing is.

    The script holds an exclusive kernel lock (flock) on LOCK_FILE for as long as
    it runs, and the kernel drops it the moment that process ends. Trying to take
    a shared lock without waiting therefore tells us, without root and without
    disturbing anything, whether a run is in progress.
    """
    try:
        fd = os.open(LOCK_FILE, os.O_RDONLY)
    except OSError:
        return ""                      # no lock file: nothing has run since boot
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except OSError:
        pass                           # could not get it: someone holds it
    else:
        return ""                      # got it at once: nobody is running
    finally:
        os.close(fd)                   # also drops our shared lock, if we got one
    try:
        with open(LOCK_INFO) as f:
            return (f.read().split() + ["", "update"])[1]
    except OSError:
        return "update"                # held, but the note is not written yet


QUEUE_STATES = ("queued", "downloading", "verifying", "done", "current", "paused", "failed")
UNFINISHED = ("queued", "downloading", "verifying", "paused", "failed", "interrupted")
ZIM_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.zim")


def queue(running, listed):
    """The updater's own record of each collection in the update in hand (or the last one), with
    how much of each file is on disk now. The file is written by root; it is still read as data.
    It is brought into line with the list as it is now: a collection removed since is left out,
    and one added since is shown as waiting for the next update."""
    rows, seen = [], set()
    for line in read("queue").split("\n")[:300]:
        fields = (line.split("\t") + [""] * 5)[:5]
        entry, state, name, size, note = fields
        if not ENTRY.fullmatch(entry) or state not in QUEUE_STATES or entry in seen or (listed and entry not in listed):
            continue
        seen.add(entry)
        if not ZIM_NAME.fullmatch(name):
            name = ""
        have = 0
        if name:
            try:
                have = os.path.getsize(os.path.join(ZIM_DIR, name))
            except OSError:
                pass
        # A line still saying "downloading" when nothing is running was cut off: power loss, or a stopped container.
        if state in ("downloading", "verifying") and not running:
            state = "interrupted"
        rows.append({"entry": entry, "state": state, "file": name, "have": have,
                     "total": int(size) if size.isascii() and size.isdigit() and len(size) <= 15 else 0, "note": note[:200]})
    if rows:                        # before any update there is no record, and nothing to add to
        rows += [{"entry": e, "state": "queued", "file": "", "have": 0, "total": 0, "note": "added since the last update"}
                 for e in listed if e not in seen]
    return rows


def status():
    state, holder = read("state"), lock_holder()
    alive = holder == "update"            # a background update the page can pause
    if state == "running" and not holder:
        state = "interrupted"
    files = []
    try:
        for name in sorted(os.listdir(ZIM_DIR)):
            if name.endswith(".zim"):
                path = os.path.join(ZIM_DIR, name)
                st = os.stat(path)
                files.append({"name": name, "size": st.st_size, "incomplete": os.path.exists(path + ".part"),
                              "downloaded": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))})
    except OSError:
        pass
    current, have = read("current"), 0
    if current:
        try:
            have = os.path.getsize(os.path.join(ZIM_DIR, current))
        except OSError:
            pass
    try:
        with open(HISTORY) as f:
            history = [line.rstrip("\n") for line in f.readlines()[-40:]][::-1]
    except OSError:
        history = []
    total = read("total")
    try:
        free = shutil.disk_usage(ZIM_DIR).free
    except OSError:
        free = None
    listed = [e for e in read("content-list").split() if ENTRY.fullmatch(e)]
    rows = queue(running=holder in ("update", "install"), listed=listed)
    return {"state": state or "never updated", "running": alive, "busy": bool(holder), "started": read("started"),
            "finished": read("finished"), "phase": read("phase"), "current": current, "have": have,
            "total": int(total) if total.isdigit() else 0, "files": files, "history": history,
            "list": listed, "free": free, "queue": rows,
            "needed": sum(max(r["total"] - r["have"], 0) for r in rows if r["state"] in UNFINISHED),
            # Sizes are learned as the update reaches each collection; until then "needed" leaves these out.
            "unsized": sum(1 for r in rows if r["state"] in UNFINISHED and not r["total"]),
            "now": time.strftime("%Y-%m-%d %H:%M:%S"), "version": VERSION, **MODE}


class CatalogUnavailable(Exception):
    """Kiwix's catalogue could not be read, and there is no earlier copy to show."""


ATOM = "{http://www.w3.org/2005/Atom}"
ZIM_LINK = re.compile(r"/zim/([A-Za-z0-9_-]+)/([A-Za-z0-9][A-Za-z0-9._-]*)_\d{4}-\d{2}[a-z]?\.zim(?:\.meta4)?$")
FEEDS = {}                          # address -> (when fetched, parsed result)
FEEDS_LOCK = threading.Lock()
OUTBOUND = threading.BoundedSemaphore(2)    # visitors cannot make the box open many connections at once
FETCHED = []                        # when the last documents were fetched
FETCHES_PER_MINUTE = 30


def _text(node, tag):
    found = node.find(tag)
    return " ".join("".join(found.itertext()).split()) if found is not None else ""


def safe_xml(text):
    """Parse a catalogue document. One that declares entities is refused: that is how XML is made to
    expand without limit or to read files, and the catalogue never needs it."""
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise ValueError("unexpected document")
    return ET.fromstring(text)   # noqa: S314 (entity declarations are refused on the line above; standard library only, by design)


def parse_entries(xml):
    """Kiwix's list of collections -> what the page shows. Entries that cannot be downloaded by name are left out."""
    feed = safe_xml(xml)
    items, skipped = [], 0
    for node in feed.iter(ATOM + "entry"):
        link = next((a for a in node.iter(ATOM + "link") if a.get("type") == "application/x-zim"), None)
        match = ZIM_LINK.search(urlsplit(link.get("href", "")).path) if link is not None else None
        if not match:
            skipped += 1            # a file the updater cannot find by "name_YYYY-MM.zim" (or a re-issue, "name_YYYY-MMb.zim")
            continue
        length = link.get("length", "")
        items.append({"entry": f"{match.group(1)}/{match.group(2)}", "title": _text(node, ATOM + "title")[:200],
                      "summary": _text(node, ATOM + "summary")[:400], "language": _text(node, ATOM + "language")[:40],
                      "category": _text(node, ATOM + "category")[:40], "updated": _text(node, ATOM + "updated")[:10],
                      "size": int(length) if length.isdigit() else 0})
    total = _text(feed, ATOM + "totalResults")
    return {"items": items, "skipped": skipped, "total": int(total) if total.isascii() and total.isdigit() else len(items) + skipped}


def parse_filters(languages_xml, categories_xml):
    languages = []
    for node in safe_xml(languages_xml).iter(ATOM + "entry"):
        code = _text(node, "{http://purl.org/dc/terms/}language")
        if re.fullmatch(r"[a-z]{2,3}", code):
            languages.append({"code": code, "name": _text(node, ATOM + "title")[:60]})
    categories = [name for name in (_text(n, ATOM + "title") for n in safe_xml(categories_xml).iter(ATOM + "entry"))
                  if re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name)]
    return {"languages": languages, "categories": categories}


def fetch(address):
    """One document from the catalogue, as text. Bounded in size and time, and never a document that defines entities."""
    now = time.monotonic()
    with FEEDS_LOCK:                # visitors cannot make the box fetch without limit, whatever they search for
        FETCHED[:] = [t for t in FETCHED if now - t < 60]
        if len(FETCHED) >= FETCHES_PER_MINUTE:
            raise CatalogUnavailable("busy")
        FETCHED.append(now)
    if not OUTBOUND.acquire(timeout=5):
        raise CatalogUnavailable("busy")
    try:
        request = urllib.request.Request(CATALOG + address, headers={"User-Agent": "faredge/" + VERSION})
        with urllib.request.urlopen(request, timeout=15) as reply:   # noqa: S310 (CATALOG is fixed at start, not taken from a visitor)
            body = reply.read(MAX_FEED + 1)
    except (OSError, ValueError, http.client.HTTPException) as err:
        raise CatalogUnavailable(type(err).__name__) from err
    finally:
        OUTBOUND.release()
    if len(body) > MAX_FEED or b"<!DOCTYPE" in body or b"<!ENTITY" in body:
        raise CatalogUnavailable("unexpected document")
    return body.decode("utf-8", "replace")


def _cache_file(key, pinned=False):
    """Where a copy is kept on disk. Pinned copies (the filters and the first page of an
    unfiltered listing) are what an offline box shows first, so searches never push them out."""
    kind = "catalog-keep-" if pinned else "catalog-"
    return os.path.join(CACHE_DIR, kind + hashlib.sha256(key.encode()).hexdigest()[:24] + ".json") if CACHE_DIR else ""


def cached(key, build, pinned=False):
    """build() fetched at most every CACHE_SECONDS. If the catalogue cannot be reached, the last
    copy is returned and marked stale, including one kept on disk from before a restart."""
    path = _cache_file(key, pinned)
    now = time.time()
    with FEEDS_LOCK:
        hit = FEEDS.get(key)
    if hit and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    try:
        result = build()
    except (CatalogUnavailable, ET.ParseError, ValueError) as err:
        if not hit and path:
            try:
                with open(path, encoding="utf-8") as f:
                    hit = (0, json.load(f))
            except (OSError, ValueError):
                hit = None
        if hit:
            return {**hit[1], "stale": True}
        raise CatalogUnavailable(str(err)) from err
    result = {**result, "fetched": time.strftime("%Y-%m-%d %H:%M", time.localtime(now)), "stale": False}
    with FEEDS_LOCK:
        if len(FEEDS) >= 64:
            FEEDS.pop(min(FEEDS, key=lambda k: FEEDS[k][0]))
        FEEDS[key] = (now, result)
    if path:
        try:
            names = sorted((n for n in os.listdir(CACHE_DIR) if n.startswith("catalog-") and not n.startswith("catalog-keep-")),
                           key=lambda n: os.path.getmtime(os.path.join(CACHE_DIR, n)))
            for old in names[:-40]:
                os.remove(os.path.join(CACHE_DIR, old))
            new = f"{path}.{os.getpid()}.{threading.get_ident()}.new"      # two requests never write the same file
            with open(new, "w", encoding="utf-8") as f:
                json.dump(result, f)
            os.replace(new, path)
        except OSError:
            pass                    # a copy for offline viewing is a convenience, not a requirement
    return result


def catalog(query):
    """One page of the catalogue for a search. Only known, checked values are passed on to Kiwix."""
    q = " ".join(query.get("q", [""])[0].split())[:80]
    lang = query.get("lang", [""])[0]
    category = query.get("category", [""])[0]
    start = query.get("start", ["0"])[0]
    params = {"count": PAGE_SIZE, "start": int(start) if start.isascii() and start.isdigit() and len(start) <= 6 else 0}
    if q:
        params["q"] = q
    if re.fullmatch(r"[a-z]{2,3}", lang):
        params["lang"] = lang
    if re.fullmatch(r"[A-Za-z0-9_-]{1,40}", category):
        params["category"] = category
    address = "/catalog/v2/entries?" + urlencode(params)
    first_page = params["start"] == 0 and "q" not in params and "category" not in params and params.get("lang", "eng") == "eng"
    page = cached(address, lambda: parse_entries(fetch(address)), pinned=first_page)
    # Where the next page starts is counted in Kiwix's entries, not in the ones shown: some are left out.
    following = params["start"] + PAGE_SIZE
    return {**page, "start": params["start"], "next": following, "more": following < page["total"]}


def filters():
    return cached("filters", lambda: parse_filters(fetch("/catalog/v2/languages"), fetch("/catalog/v2/categories")), pinned=True)


# The names this box is reached by, as the installer knows them (comma-separated): the hotspot
# alias and the names the certificate covers.
BOX_NAMES = {n.strip().lower() for n in os.environ.get("BOX_NAMES", "").split(",") if n.strip()}
# Endings that cannot be registered on the public internet, so no outside website can own one.
PRIVATE_ENDINGS = (".local", ".lan", ".home.arpa", ".internal", ".localhost")


def host_ok(host):
    """Is this request addressed to the box itself?

    With no password, a web page somewhere else must not be able to use the box. The request
    header the box's own pages send stops ordinary cross-site requests. What it does not stop is
    "DNS rebinding": a page on the attacker's domain whose address is switched to the box's, so
    the browser treats the box as part of that page's site. Such a request still names the
    attacker's domain in its Host header, so the box answers only to names no outside site can
    own: an IP address, a single-label name (faredge), a private ending (box.lan, mybox.local),
    or a name the installer was told about.
    """
    name = (host or "").strip().lower()
    if name.startswith("["):                         # [IPv6]:port
        name = name[1:].split("]", 1)[0]
    elif name.count(":") == 1:                       # name:port or IPv4:port
        name = name.rsplit(":", 1)[0]
    name = name.rstrip(".")
    if not name or len(name) > 253:
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    return "." not in name or name.endswith(PRIVATE_ENDINGS) or name in BOX_NAMES


ACTIONS_TAKEN = []              # when the last actions were taken, by anyone
ACTIONS_PER_MINUTE = 30
ACTIONS_LOCK = threading.Lock()

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "index.html"), encoding="utf-8") as _f:
    PAGE = _f.read()
with open(os.path.join(HERE, "home.html"), encoding="utf-8") as _f:
    HOME = _f.read()                    # the front page of the box
with open(os.path.join(HERE, "curated.json"), encoding="utf-8") as _f:
    CURATED = json.load(_f)             # preparedness collections, grouped: what the catalogue opens on


class Handler(BaseHTTPRequestHandler):
    server_version = "faredge"
    timeout = 30                    # a client that stops sending cannot hold a thread forever

    def send(self, code, body, ctype="application/json", extra=None):
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def host_refused(self):
        """Answer only to this box's own names and addresses (see host_ok). Sends the refusal itself."""
        if host_ok(self.headers.get("Host", "")):
            return False
        self.close_connection = True
        self.send(421, {"ok": False, "message": "This box does not answer to that name. Open it by its own address."})
        return True

    def do_GET(self):
        if self.host_refused():
            return
        url = urlsplit(self.path)
        path = url.path
        if path in ("/", "/index.html"):
            self.send(200, PAGE, "text/html")
        elif path == "/home":
            self.send(200, HOME, "text/html")
        elif path == "/api/curated":
            self.send(200, CURATED)
        elif path == "/api/status":
            self.send(200, status())
        elif path in ("/api/catalog", "/api/catalog/filters"):
            try:
                self.send(200, filters() if path.endswith("filters") else catalog(parse_qs(url.query)))
            except CatalogUnavailable:
                self.send(502, {"ok": False, "message": "The catalogue could not be reached. This box needs the internet to show it."})
        else:
            self.send(404, {"ok": False, "message": "Not found"})

    def do_POST(self):
        # One request per connection: a refusal leaves any body unread, and it must not be taken for another request.
        self.close_connection = True
        if self.host_refused():
            return
        path = urlsplit(self.path).path
        action = path.rsplit("/", 1)[-1]
        if path == "/api/content/" + action and action in LIST_ACTIONS:
            command = ["content", action]
        elif path == "/api/" + action and action in ACTIONS:
            command = [action]
        else:
            return self.send(404, {"ok": False, "message": "Not found"})
        # A custom header cannot be sent cross-site without a preflight we never answer.
        if self.headers.get("X-Requested-With") != "faredge" or self.headers.get("Transfer-Encoding"):
            return self.send(403, {"ok": False, "message": "Forbidden"})
        if len(command) == 2:
            try:
                length = int(self.headers.get("Content-Length", ""))
                if not 0 < length <= 1024:
                    raise ValueError
                entry = json.loads(self.rfile.read(length)).get("entry")
                if not isinstance(entry, str) or not ENTRY.fullmatch(entry) or len(entry) > 200:
                    raise ValueError
            except (ValueError, TypeError, AttributeError, RecursionError, OSError):
                return self.send(400, {"ok": False, "message": "Bad request"})
            command.append(entry)
        # No password: see the top of this file. Besides the header and the checks above, the
        # box is protected by the free-space check before each download, the cap on the list,
        # and this limit on how often anyone at all may press these buttons.
        now = time.monotonic()
        with ACTIONS_LOCK:
            ACTIONS_TAKEN[:] = [t for t in ACTIONS_TAKEN if now - t < 60]
            if len(ACTIONS_TAKEN) >= ACTIONS_PER_MINUTE:
                return self.send(429, {"ok": False, "message": "Too many requests just now. Try again in a minute."},
                                 extra={"Retry-After": "60"})
            ACTIONS_TAKEN.append(now)
        try:
            run = subprocess.run([*CMD, *command], capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            # Only the wait ended. The command runs as root and may still be working.
            return self.send(504, {"ok": False, "message": "This is taking longer than expected and may still be working. "
                                                           "Check Activity below before trying again."})
        except OSError as err:
            return self.send(500, {"ok": False, "message": f"Could not run the {action} command: {type(err).__name__}"})
        text = (run.stdout + run.stderr).strip().splitlines()
        message = text[-1] if text else action
        for code in ("\x1b[1;32m==>\x1b[0m ", "\x1b[1;31mxx\x1b[0m  ", "\x1b[1;33m!!\x1b[0m  "):
            message = message.replace(code, "")
        self.send(200 if run.returncode == 0 else 409, {"ok": run.returncode == 0, "message": message})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer((LISTEN_HOST or "127.0.0.1", int(LISTEN_PORT)), Handler).serve_forever()
