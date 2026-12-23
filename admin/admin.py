#!/usr/bin/env python3
"""faredge console: the home page, status, the catalogue, and the actions behind them.

There are no passwords. Anyone who can reach the box on its network may read, add, remove
and download: being on the network is the permission (the hotspot's Wi-Fi password, where
there is one, is what grants it). What protects the box instead: every request that acts
must carry a header that a page on another site cannot send, every value is checked against
a strict pattern before it reaches a command, and actions are limited in number for everyone
together.
"""
import fcntl, hashlib, ipaddress, json, os, re, shlex, shutil, subprocess, sys, threading, time
import http.client, urllib.error, urllib.request
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import health, names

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
KIWIX_BASE = os.environ.get("KIWIX_BASE", "https://download.kiwix.org/zim").rstrip("/")   # where updates are downloaded from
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


def held(path):
    """Is another program holding this kernel lock right now? See lock_holder."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def lock_holder():
    """What is running right now ("update" or "install"), or "" if nothing is.

    The script holds an exclusive kernel lock (flock) on LOCK_FILE for as long as
    it runs, and the kernel drops it the moment that process ends. Trying to take
    a shared lock without waiting therefore tells us, without root, whether a run is
    in progress. (A run that starts at that very moment tries again: acquire_lock.)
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
# Maps: one line per area in the console's copy of the list, "<name> <west,south,east,north> <max zoom>".
MAPS_DIR = os.path.join(ZIM_DIR, "maps")
MAP_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
MAP_FILE = re.compile(r"maps/([a-z0-9][a-z0-9-]{0,39})\.pmtiles")
MAPS_TOOL = os.environ.get("FAREDGE_MAPS_TOOL", "/usr/local/lib/faredge/bin/pmtiles")
MAPS_BUILDS = os.environ.get("FAREDGE_MAPS_BUILDS", "https://build-metadata.protomaps.dev/builds.json")
MAPS_SOURCE_BASE = os.environ.get("FAREDGE_MAPS_SOURCE", "https://build.protomaps.com")


def file_size(name):
    """Bytes on disk now for a file the updater names: a collection, or a map (finished or still downloading)."""
    if ZIM_NAME.fullmatch(name):
        paths = [os.path.join(ZIM_DIR, name)]
    elif m := MAP_FILE.fullmatch(name):
        paths = [os.path.join(MAPS_DIR, m.group(1) + ".pmtiles"), os.path.join(MAPS_DIR, m.group(1) + ".downloading.pmtiles")]
        if os.path.exists(os.path.join(MAPS_DIR, m.group(1) + ".refresh")):
            paths = paths[1:]       # a newer map is on its way: the one stored says nothing about how far it is
    else:
        return 0
    for path in paths:
        try:
            return os.path.getsize(path)
        except OSError:
            pass
    return 0


def parse_box(text):
    """"west,south,east,north" -> four floats, or None if it is not a real box on the map."""
    parts = text.split(",") if isinstance(text, str) else []
    try:
        w, s, e, n = (float(p) for p in parts)
    except ValueError:
        return None
    if len(parts) != 4 or not (-180 <= w < e <= 180 and -85.06 <= s < n <= 85.06):
        return None
    return w, s, e, n


def areas():
    """The map areas on the box's list, each with whether its map is stored and how big it is."""
    rows = []
    for line in read("maps-list").split("\n")[:200]:
        parts = line.split()
        if len(parts) != 3 or not MAP_NAME.fullmatch(parts[0]) or not parse_box(parts[1]) or not parts[2].isascii() \
                or not parts[2].isdigit() or int(parts[2]) > 15:
            continue
        path = os.path.join(MAPS_DIR, parts[0] + ".pmtiles")
        stored = os.path.isfile(path) and not os.path.islink(path)
        rows.append({"name": parts[0], "box": [float(x) for x in parts[1].split(",")], "zoom": int(parts[2]),
                     "stored": stored, "size": os.path.getsize(path) if stored else 0,
                     # Each map is cut from a world map made that day or the day before.
                     "date": int(os.path.getmtime(path)) if stored else 0,
                     "refreshing": stored and os.path.exists(os.path.join(MAPS_DIR, parts[0] + ".refresh"))})
    return rows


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
        if not (ZIM_NAME.fullmatch(name) or MAP_FILE.fullmatch(name)):
            name = ""
        have = file_size(name) if name else 0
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
    current = read("current")
    have = file_size(current) if current else 0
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
    maps = areas()
    # The downloads list covers collections and map areas alike; a map's line is "maps/<name>".
    rows = queue(running=holder in ("update", "install"), listed=listed + ["maps/" + a["name"] for a in maps])
    return {"state": state or "never updated", "running": alive, "busy": bool(holder), "started": read("started"),
            "finished": read("finished"), "phase": read("phase"), "current": current, "have": have,
            "total": int(total) if total.isdigit() else 0, "files": files, "history": history,
            "list": listed, "maps": maps, "maps_ready": os.access(MAPS_TOOL, os.X_OK), "free": free, "queue": rows,
            "drive": drives(),
            "needed": sum(max(r["total"] - r["have"], 0) for r in rows if r["state"] in UNFINISHED),
            # Sizes are learned as the update reaches each collection; until then "needed" leaves these out.
            "unsized": sum(1 for r in rows if r["state"] in UNFINISHED and not r["total"]),
            "now": time.strftime("%Y-%m-%d %H:%M:%S"), "epoch": int(time.time()), "clock_sure": clock_sure(), "version": VERSION, **MODE}


# Drives plugged in, as the last look found them, and the copy in hand: written by the command (cmd_drive in install.sh).
DRIVE_LOCK = os.environ.get("FAREDGE_DRIVE_LOCK", "/run/faredge-drive.flock")
DRIVE_ID = re.compile(r"[0-9a-f]{12}")
DRIVE_LOOK_LASTS = 600          # seconds: after that somebody may have plugged in another
DRIVE_STATES = ("starting", "running", "done", "failed", "stopped")
# A collection's name without its folder and date, an entry of the box's list, or a map area.
DRIVE_PICK = re.compile(r"maps/[a-z0-9][a-z0-9-]{0,39}|(?:[A-Za-z0-9_-]+/)?[A-Za-z0-9][A-Za-z0-9._-]{0,199}")


def drive_job():
    lines = (read("drive-job").split("\n") + [""] * 5)[:5]
    return dict(zip(("state", "what", "id", "label", "said"), lines, strict=True)) if lines[0] in DRIVE_STATES else None


def drives():
    """What the page shows about drives."""
    try:
        found = json.loads(read("drives") or "{}")
        fresh = 0 <= time.time() - found.get("looked", 0) < DRIVE_LOOK_LASTS
    except (ValueError, TypeError, AttributeError):
        found, fresh = {}, False
    job = drive_job()
    if job and job["state"] in ("starting", "running") and not held(DRIVE_LOCK):
        job = drive_job()                # it may have ended just now, after the first reading
        if job and job["state"] in ("starting", "running"):       # cut off: power loss, or a stopped container
            job.update(state="failed", said="The copy was cut off. What was copied before is kept. "
                                            "Look for drives again before you unplug it or start again.")
    elif job and job["state"] in ("starting", "running"):
        now = (read("drive-now").split("\n") + [""] * 3)[:3]
        if now[1].isascii() and now[1].isdigit():
            try:
                have = os.path.getsize(now[2])
            except OSError:
                have = None              # a drive the computer mounted for one person only: this page may not look into it
            job.update(file=now[0][:200], total=int(now[1][:15]), have=have)
    return {"looked": found.get("looked", 0) if fresh else 0, "given": found.get("given", True) is not False,
            "drives": found.get("drives", []) if fresh else [], "job": job}


CLOCK_STATE = os.environ.get("FAREDGE_CLOCK_STATE", "/run/faredge.clock")
TIMEDATECTL = os.environ.get("FAREDGE_TIMEDATECTL", "timedatectl")
CLOCK_NTP = os.environ.get("FAREDGE_CLOCK_NTP", "/run/systemd/timesync/synchronized")   # where timedatectl cannot answer
SYNCED = {"checked": None, "yes": False}


def clock_sure():
    """Does the box know the time? The start-up service leaves a note when it does not; the internet may have told it since."""
    try:
        with open(CLOCK_STATE) as f:
            if f.read().strip() not in ("unconfirmed", "device"):
                return True
    except OSError:
        return True
    if SYNCED["checked"] is None or time.monotonic() - SYNCED["checked"] > 20:
        try:
            run = subprocess.run([TIMEDATECTL, "show", "-p", "NTPSynchronized", "--value"], capture_output=True, text=True,
                                 timeout=5, check=False)
            SYNCED["yes"] = run.stdout.strip() == "yes"
        except (OSError, subprocess.TimeoutExpired):
            SYNCED["yes"] = False
        SYNCED["yes"] = SYNCED["yes"] or os.path.exists(CLOCK_NTP)
        SYNCED["checked"] = time.monotonic()
    return SYNCED["yes"]


# Search inside the saved maps. Each map's names are read from the map itself, once, in the background (see names.py), so it
# makes no difference whether the map was downloaded, refreshed or copied from a drive.
NAMES_DIR = os.environ.get("NAMES_DIR", "/var/lib/faredge-maps")
SEARCHES = threading.BoundedSemaphore(4)
UNREADABLE = {}        # maps whose names could not be read: what the file was then, and when. Tried again when it changes, or in an hour

INDEXING = ""          # the one being read right now


def index_of(area):
    return os.path.join(NAMES_DIR, area + ".names")


def index_maps():
    """Bring the indexes in line with the maps on the box: make what is missing or old, delete what is no longer needed."""
    global INDEXING
    INDEXING = ""
    stored = [a["name"] for a in areas() if a["stored"]]
    for old in os.listdir(NAMES_DIR):
        if old.endswith((".names", ".new")) and old.split(".names")[0] not in stored:
            os.unlink(os.path.join(NAMES_DIR, old))
    for area in stored:
        source = os.path.join(MAPS_DIR, area + ".pmtiles")
        try:
            mark = names.stamp(source)
        except OSError:
            continue                                       # removed a moment ago
        failed = UNREADABLE.get(area)
        if (failed and failed[0] == mark and time.monotonic() - failed[1] < 3600) or names.is_current(source, index_of(area)):
            continue
        if shutil.disk_usage(NAMES_DIR).free < max(500_000_000, os.path.getsize(source) // 4):
            continue                                       # room may be made later
        program = os.path.join(os.path.dirname(os.path.abspath(__file__)), "names.py")
        INDEXING = area
        try:
            run = subprocess.run(["nice", "-n", "19", sys.executable, "-I", program, source, index_of(area)],      # noqa: S607
                                 capture_output=True, text=True, timeout=7200, check=False)
            # (one stopped for want of memory says nothing itself)
            wrong = (run.stderr.strip()[-300:] or f"{source}: stopped with {run.returncode}") if run.returncode else ""
        except subprocess.TimeoutExpired:
            wrong = f"{source} took too long"
        INDEXING = ""
        UNREADABLE.pop(area, None)
        if wrong:
            UNREADABLE[area] = mark, time.monotonic()
            if os.path.exists(index_of(area) + ".new"):
                os.unlink(index_of(area) + ".new")
            print("map names:", wrong, flush=True)


def keep_names(every=30):
    while True:
        try:
            index_maps()
        except (OSError, subprocess.SubprocessError) as e:
            print("map names:", e, flush=True)
        time.sleep(every)


def search_names(query):
    """Names in the saved maps, nearest to the given point first."""
    text = query.get("q", [""])[0]
    lat, lon = (float(query.get(k, ["0"])[0]) for k in ("lat", "lon"))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or len(text) > 200:       # (a number that is not one fails here too)
        raise ValueError
    rows, waiting = [], []
    for area in areas():
        if area["stored"]:
            try:
                rows += names.find(index_of(area["name"]), text, lat, lon)
            except names.sqlite3.Error:
                if area["name"] not in UNREADABLE or INDEXING == area["name"]:
                    waiting.append(area["name"])           # not made yet
    return {"results": names.tidy(rows, 20), "waiting": waiting}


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


# Newer editions. The publisher's own folder listing is read, the same one the updater picks files from, so
# what is called newer here is what an update would download. It is read in the background, when a page
# asks, and at most every CHECK_EVERY seconds: a box with no internet shows what it last knew, and when.
CHECK_EVERY = 12 * 3600
CHECK_RETRY = 15 * 60               # after a check that could not reach the publisher
CHECK_ADDED = 60                    # after a collection was added that the last check did not ask about
EDITION = re.compile(r"""["'/>](([A-Za-z0-9][A-Za-z0-9._-]*)_(\d{4}-\d{2}[a-z]?)\.zim)["'<]""")
LISTED_SIZE = re.compile(r"\s(\d+(?:\.\d+)?)([KMGT])\s*$")
CHECK_LOCK = threading.Lock()       # held while a check runs, so there is never more than one
CHECKED = {"tried": None, "known": None}


def _editions_file():
    return os.path.join(CACHE_DIR, "editions.json") if CACHE_DIR else ""


def known_editions():
    """What the last check found: when, whether every folder was read, the entries asked about, and
    {entry: [file, size]} for those the publisher has."""
    if CHECKED["known"] is None:
        known = {}
        try:
            with open(_editions_file(), encoding="utf-8") as f:
                known = json.load(f)
        except (OSError, ValueError):
            pass
        good = (isinstance(known, dict) and isinstance(known.get("newest"), dict) and isinstance(known.get("asked"), list)
                and type(known.get("checked")) in (int, float) and 0 <= known["checked"] < 1e11)
        if good and known["checked"] > time.time() + 60:
            known["checked"] = 0    # the box's clock was, or is, wrong: the answers are kept, their time is not known
        CHECKED["known"] = known if good else {"checked": 0, "ok": True, "asked": [], "newest": {}}
    return CHECKED["known"]


def read_folder(folder):
    """The newest edition of everything in one of the publisher's folders: {name: [file, about how many bytes]}.
    A folder the publisher does not have is an empty one, as it is for the updater; any other trouble is an error."""
    if not OUTBOUND.acquire(timeout=5):
        raise CatalogUnavailable("busy")
    try:
        request = urllib.request.Request(f"{KIWIX_BASE}/{folder}/", headers={"User-Agent": "faredge/" + VERSION})
        with urllib.request.urlopen(request, timeout=20) as reply:   # noqa: S310 (a fixed address and a checked folder name)
            body = reply.read(MAX_FEED + 1)
    except urllib.error.HTTPError as err:
        with err:
            if err.code == 404:
                return {}
            raise CatalogUnavailable(str(err.code)) from err
    except (OSError, ValueError, http.client.HTTPException) as err:
        raise CatalogUnavailable(type(err).__name__) from err
    finally:
        OUTBOUND.release()
    if len(body) > MAX_FEED:
        raise CatalogUnavailable("unexpected document")
    newest, text = {}, body.decode("utf-8", "replace")
    for hit in EDITION.finditer(text):
        name, prefix = hit.group(1), hit.group(2)
        if prefix not in newest or name > newest[prefix][0]:
            # The size ends the line, where the listing gives one. With several files on a line it is not known whose it is.
            rest, end, _ = text[hit.end():hit.end() + 400].partition("\n")
            size = LISTED_SIZE.search(rest) if end and all(m.group(1) == name for m in EDITION.finditer(rest)) else None
            newest[prefix] = [name, int(float(size.group(1)) * 1024 ** ("KMGT".index(size.group(2)) + 1)) if size else 0]
    if not newest:
        raise CatalogUnavailable("no files in the listing")     # a sign-in page or an error page, not a folder of files
    return newest


def check_editions(listed):
    """Look up the newest edition of each collection on the list. What could not be read keeps its last known answer."""
    before, newest, ok = known_editions()["newest"], {}, True
    for folder in sorted({e.split("/")[0] for e in listed}):
        try:
            found = read_folder(folder)
        except CatalogUnavailable:
            found, ok = None, False
        for entry in listed:
            if entry.split("/")[0] == folder:
                hit = before.get(entry) if found is None else found.get(entry.split("/")[1])
                if hit:
                    newest[entry] = hit
    # The time shown is of the last check that worked: a failed one does not make old answers look new.
    known = {"checked": time.time() if ok else known_editions()["checked"], "ok": ok, "asked": listed, "newest": newest}
    CHECKED["known"] = known
    if CACHE_DIR:
        try:
            new = _editions_file() + ".new"
            with open(new, "w", encoding="utf-8") as f:
                json.dump(known, f)
            os.replace(new, _editions_file())
        except OSError:
            pass                    # it is looked up again after a restart


def _check_and_release(listed):
    try:
        check_editions(listed)
    finally:
        CHECK_LOCK.release()


def start_check(listed):
    """Start a check in the background if one is due. Never waits for the internet."""
    known, now = known_editions(), time.monotonic()
    added = any(e not in known["asked"] for e in listed)
    recent = known["ok"] and 0 <= time.time() - known["checked"] < CHECK_EVERY and not added
    wait = CHECK_ADDED if added else CHECK_RETRY
    if not listed or recent or (CHECKED["tried"] is not None and now - CHECKED["tried"] < wait):
        return
    if CHECK_LOCK.acquire(blocking=False):
        CHECKED["tried"] = now
        try:
            threading.Thread(target=_check_and_release, args=(listed,), daemon=True).start()
        except RuntimeError:        # no more threads just now: the next page to ask tries again
            CHECK_LOCK.release()


def editions():
    """Each collection on the list: the edition stored here, the newest published, and whether that is newer."""
    if MODE["content"] == "proxy":
        return {"items": [], "newer": 0, "size": 0, "checked": "", "checking": False, "ok": True}
    listed = [e for e in read("content-list").split() if ENTRY.fullmatch(e)]
    start_check(listed)
    known = known_editions()
    try:
        files = [n for n in os.listdir(ZIM_DIR) if n.endswith(".zim") and not os.path.exists(os.path.join(ZIM_DIR, n + ".part"))]
    except OSError:
        files = []
    items = []
    for entry in listed:
        name = re.compile(re.escape(entry.split("/")[1]) + r"_(\d{4}-\d{2}[a-z]?)\.zim")
        have = max((m.group(1) for m in map(name.fullmatch, files) if m), default="")
        hit = known["newest"].get(entry)
        match = name.fullmatch(hit[0]) if isinstance(hit, list) and len(hit) == 2 and isinstance(hit[0], str) else None
        newest = match.group(1) if match else ""
        newer = bool(have and newest > have)
        items.append({"entry": entry, "stored": have, "newest": newest, "newer": newer,
                      "missing": known["ok"] and entry in known["asked"] and not newest,
                      "size": hit[1] if newer and isinstance(hit[1], int) else 0})
    return {"items": items, "newer": sum(i["newer"] for i in items), "size": sum(i["size"] for i in items),
            "checked": time.strftime("%Y-%m-%d %H:%M", time.localtime(known["checked"])) if known["checked"] else "",
            "checking": CHECK_LOCK.locked(), "waiting": any(e not in known["asked"] for e in listed), "ok": bool(known.get("ok", True))}


MAP_SOURCE = {"url": "", "when": 0.0}
MAP_SIZE = re.compile(r"archive size of ([0-9]+(?:\.[0-9]+)?) ([kKMGT]?B)")
MAP_UNITS = {"B": 1, "KB": 10**3, "MB": 10**6, "GB": 10**9, "TB": 10**12}


def map_source():
    """The address of the newest world map, looked up at most once an hour."""
    if MAP_SOURCE["url"] and time.time() - MAP_SOURCE["when"] < 3600:
        return MAP_SOURCE["url"]
    if not OUTBOUND.acquire(timeout=5):
        raise CatalogUnavailable("busy")
    try:
        request = urllib.request.Request(MAPS_BUILDS, headers={"User-Agent": "faredge/" + VERSION})
        with urllib.request.urlopen(request, timeout=15) as reply:   # noqa: S310 (a fixed address, not a visitor's)
            builds = json.loads(reply.read(MAX_FEED))
        # The newest build by its name (a date), whatever order the list is in.
        key = max(b["key"] for b in builds if isinstance(b, dict) and re.fullmatch(r"[0-9]{8}\.pmtiles", str(b.get("key"))))
    except (OSError, ValueError, KeyError, IndexError, TypeError, http.client.HTTPException) as err:
        raise CatalogUnavailable(type(err).__name__) from err
    finally:
        OUTBOUND.release()
    if not isinstance(key, str) or not re.fullmatch(r"[0-9]{8}\.pmtiles", key):
        raise CatalogUnavailable("unexpected build name")
    MAP_SOURCE.update(url=f"{MAPS_SOURCE_BASE}/{key}", when=time.time())
    return MAP_SOURCE["url"]


class MapToolMissing(Exception):
    """The map tool is not installed (the installer could not fetch it)."""


ESTIMATES = threading.BoundedSemaphore(2)   # each count runs the map tool for up to a minute; a Pi has four cores
ESTIMATES_TAKEN = []                        # kept apart from the actions, so counting cannot use up Pause
ESTIMATES_PER_MINUTE = 20


def area_size(box, zoom):
    """Bytes an area would take, counted by the map tool without downloading the area."""
    if not os.access(MAPS_TOOL, os.X_OK):
        raise MapToolMissing
    source = map_source()
    try:
        run = subprocess.run([MAPS_TOOL, "extract", source, "/dev/null", f"--bbox={box}", f"--maxzoom={zoom}", "--dry-run"],
                             capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise CatalogUnavailable(type(err).__name__) from err
    found = MAP_SIZE.findall(run.stdout + run.stderr)
    if run.returncode != 0 or not found:
        raise CatalogUnavailable("no size")
    number, unit = found[-1]
    return int(float(number) * MAP_UNITS[unit.upper()])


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
with open(os.path.join(HERE, "maps.html"), encoding="utf-8") as _f:
    MAPS_PAGE = _f.read()               # Manage: map areas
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

    @staticmethod
    def checked_arguments(command, body):
        """The arguments for a list change, from the request body, or ValueError. Every value is checked
        here and again by the command itself, and each becomes exactly one argument (there is no shell)."""
        if command[0] == "clock":
            epoch = body.get("epoch")
            if type(epoch) is not int or not 10**9 <= epoch < 10**10:
                raise ValueError
            return [str(epoch)]
        if command[0] == "drive":
            drive, names = body.get("drive"), body.get("names", [])
            if not isinstance(drive, str) or not DRIVE_ID.fullmatch(drive) or not isinstance(names, list) or len(names) > 500 \
                    or not all(isinstance(n, str) and DRIVE_PICK.fullmatch(n) for n in names):
                raise ValueError
            return [drive, *names]
        if command[0] == "content":
            entry = body.get("entry")
            if not isinstance(entry, str) or not ENTRY.fullmatch(entry) or len(entry) > 200:
                raise ValueError
            return [entry]
        name = body.get("name")
        if command[1] in ("refresh", "remove"):
            if not isinstance(name, str) or not MAP_NAME.fullmatch(name):
                raise ValueError
            return [name]
        box, zoom = body.get("box"), body.get("zoom")
        if not (isinstance(box, list) and len(box) == 4
                and all(isinstance(x, (int, float)) and not isinstance(x, bool) and abs(x) <= 360 for x in box)):
            raise ValueError
        text = ",".join(f"{x:.4f}" for x in box)
        if not parse_box(text) or not isinstance(zoom, int) or isinstance(zoom, bool) or not 0 <= zoom <= 15:
            raise ValueError
        if command[1] == "estimate":
            return [text, str(zoom)]
        if not isinstance(name, str) or not MAP_NAME.fullmatch(name):
            raise ValueError
        return [name, text, str(zoom)]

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
        elif path == "/maps":
            self.send(200, MAPS_PAGE, "text/html")
        elif path == "/home":
            self.send(200, HOME, "text/html")
        elif path == "/api/curated":
            self.send(200, CURATED)
        elif path == "/api/editions":
            self.send(200, editions())
        elif path == "/api/health":
            self.send(200, {"lines": health.report("" if MODE["content"] == "proxy" else ZIM_DIR)})
        elif path == "/api/status":
            self.send(200, status())
        elif path == "/api/names":
            if not SEARCHES.acquire(timeout=3):
                return self.send(503, {"ok": False, "message": "Too many searches just now."})
            try:
                self.send(200, search_names(parse_qs(url.query)))
            except ValueError:
                self.send(400, {"ok": False, "message": "Bad request"})
            finally:
                SEARCHES.release()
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
        elif path == "/api/maps/" + action and action in ("add", "refresh", "remove", "estimate"):
            command = ["maps", action]
        elif path == "/api/drive/" + action and action in ("look", "import", "export", "stop"):
            command = ["drive", action]
        elif path == "/api/clock":
            command = ["clock", "set"]            # from the visitor's device; the command refuses if the box knows the time
        elif path == "/api/maps/update":
            command = ["update", "maps"]          # download the map areas only, not every collection
        elif path == "/api/" + action and action in ACTIONS:
            command = [action]
        else:
            return self.send(404, {"ok": False, "message": "Not found"})
        # A custom header cannot be sent cross-site without a preflight we never answer.
        if self.headers.get("X-Requested-With") != "faredge" or self.headers.get("Transfer-Encoding"):
            return self.send(403, {"ok": False, "message": "Forbidden"})
        if command[0] in ("content", "maps", "clock") or command in (["drive", "import"], ["drive", "export"]):
            try:
                length = int(self.headers.get("Content-Length", ""))
                if not 0 < length <= (64000 if command[0] == "drive" else 1024):
                    raise ValueError
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError
                command += self.checked_arguments(command, body)
            except (ValueError, TypeError, AttributeError, RecursionError, OSError):
                return self.send(400, {"ok": False, "message": "Bad request"})
        # No password: see the top of this file. Besides the header and the checks above, the
        # box is protected by the free-space check before each download, the cap on the list,
        # and this limit on how often anyone at all may press these buttons.
        estimating = command[:2] == ["maps", "estimate"]
        taken, limit = (ESTIMATES_TAKEN, ESTIMATES_PER_MINUTE) if estimating else (ACTIONS_TAKEN, ACTIONS_PER_MINUTE)
        now = time.monotonic()
        with ACTIONS_LOCK:
            taken[:] = [t for t in taken if now - t < 60]
            if len(taken) >= limit:
                return self.send(429, {"ok": False, "message": "Too many requests just now. Try again in a minute."},
                                 extra={"Retry-After": "60"})
            taken.append(now)
        if estimating:
            return self.estimate(command[2], command[3])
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

    def estimate(self, box, zoom):
        """Counting needs no root and changes nothing: the map tool reads the world map's index over the internet."""
        if not ESTIMATES.acquire(timeout=2):
            return self.send(429, {"ok": False, "message": "The box is already working out the size of other areas. "
                                                           "Try again in a moment."}, extra={"Retry-After": "10"})
        try:
            size = area_size(box, zoom)
        except MapToolMissing:
            return self.send(503, {"ok": False, "message": "The map tool is not installed. "
                                                           "Run the installer again while the box can reach the internet."})
        except CatalogUnavailable:
            return self.send(502, {"ok": False, "message": "The map server could not be reached. "
                                                           "This box needs the internet to size an area."})
        finally:
            ESTIMATES.release()
        free = shutil.disk_usage(ZIM_DIR).free if os.path.isdir(ZIM_DIR) else None
        # The map tool may keep a working copy while it assembles the file: room for twice the size is needed.
        return self.send(200, {"ok": True, "size": size, "free": free, "fits": free is None or 2 * size < free - 200_000_000})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    health.start_watch()
    if MODE["content"] != "proxy" and os.path.isdir(NAMES_DIR):
        threading.Thread(target=keep_names, daemon=True).start()
    ThreadingHTTPServer((LISTEN_HOST or "127.0.0.1", int(LISTEN_PORT)), Handler).serve_forever()
