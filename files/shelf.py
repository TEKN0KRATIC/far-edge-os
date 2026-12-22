"""The catalogue behind the Files page: what is stored on the content drive, described by its own metadata.

Three kinds of thing are listed: people's own documents (the files/ folder, any depth), the maps
(maps/*.pmtiles) and the collections (*.zim). Nothing here is ever changed. Every value comes from
a file someone else made, so it is cleaned, cut to length and treated as text.

A document is described by, in this order:
  1. a file beside it called <file name>.json: {"title", "author", "description", "category",
     "language", "date", "tags": [...]}, every key optional;
  2. what the file says about itself (PDF information, EPUB package data);
  3. its file name, and the folder it is in.
"""
import json
import os
import re
import struct
import subprocess
import time
import xml.etree.ElementTree as ET
import zipfile

READER = 2                      # raise when the reading of metadata changes, so that every file is read again
KINDS = {"document": "pdf txt md docx odt rtf csv xlsx ods", "book": "epub mobi azw3 djvu cbz",
         "image": "jpg jpeg png gif webp", "audio": "mp3 m4a ogg opus flac wav", "video": "mp4 m4v webm mkv",
         "map": "gpx kml kmz geojson pmtiles", "archive": "zip"}
KIND_OF = {ext: kind for kind, exts in KINDS.items() for ext in exts.split()}
TEXT_FIELDS = {"title": 200, "author": 200, "description": 600, "category": 60, "language": 40, "date": 10}
MAX_ITEMS = 20000
MAX_SIDECAR = 64 * 1024
MAX_PACKAGE = 2 * 1024 * 1024
MAX_INFO = 100_000              # bytes of pdfinfo's answer that are read
PDFINFO = "/usr/bin/pdfinfo"
SHOW_EVERY = 5                  # seconds between showing what a long look has found so far
# Titles that programs write when nobody gave one: the file name says more.
EMPTY_TITLE = re.compile(r"^(untitled.*|microsoft word.*|title|document\d*|.*\.(docx?|indd|pdf|qxd|tmp))$", re.I)


def clean(value, limit):
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return ""
    return " ".join("".join(c if c.isprintable() else " " for c in str(value)).split())[:limit]


def title_from_name(name):
    return clean(re.sub(r"[_\s]+", " ", os.path.splitext(name)[0]), 200) or clean(name, 200)


class Unread(Exception):
    """The file's own description could not be read this time; it is tried again later."""


def stamp(path):
    """Changes whenever the file (its permissions included), the description beside it, or the means of reading it does."""
    st = os.stat(path)
    tool = int(path.lower().endswith(".pdf") and os.access(PDFINFO, os.X_OK))
    try:
        side = os.stat(path + ".json").st_mtime_ns
    except OSError:
        side = 0
    return f"{READER}{tool}-{st.st_size}-{st.st_mtime_ns}-{st.st_ctime_ns}-{side}"


def safe_xml(data):
    """A document that declares entities is refused: that is how XML is made to expand without limit."""
    if b"<!ENTITY" in data or b"\x00" in data:       # (no zero bytes: UTF-16 would hide the word from this check)
        raise ValueError("unexpected document")
    return ET.fromstring(data)   # noqa: S314 (entity declarations are refused above; standard library only, by design)


def read_pdf(path):
    """pdfinfo (poppler) reads the PDF, in a process of its own that is stopped if it takes too long."""
    try:
        run = subprocess.Popen(["/usr/bin/timeout", "-k", "2", "15", PDFINFO, "-isodates", "-enc", "UTF-8", path],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError as err:
        raise Unread from err
    with run:
        out = run.stdout.read(MAX_INFO)         # never more than this, however much it has to say
        run.stdout.close()
    # Stopped for taking too long (124), or killed (by the memory limit, say). Not -13: that is only our not reading on.
    # 134 and -6: it gave up by itself, which is what it does when it runs out of memory.
    if run.returncode in (124, 134, 137, -6, -9):
        raise Unread
    said = {}
    for line in out.decode("utf-8", "replace").splitlines():
        key, _, value = line.partition(":")
        said.setdefault(key.strip(), value.strip())
    pages = said.get("Pages", "")
    return {"title": said.get("Title", ""), "author": said.get("Author", ""), "description": said.get("Subject", ""),
            "date": said.get("CreationDate", "")[:10], "tags": re.split(r"[,;]", said.get("Keywords", "")),
            "pages": int(pages) if pages.isascii() and pages.isdigit() and len(pages) < 8 else 0}


def read_epub(path):
    with zipfile.ZipFile(path) as book:
        def part(name):
            with book.open(name) as f:
                data = f.read(MAX_PACKAGE + 1)
            if len(data) > MAX_PACKAGE:
                raise ValueError("too large")
            return safe_xml(data)
        root = next(n for n in part("META-INF/container.xml").iter() if n.tag.endswith("}rootfile"))
        package = part(root.get("full-path", ""))
    # Only the plain text of the metadata's own entries: gathering the text inside nested ones
    # lets a tiny file take all the memory there is.
    found = {}
    metadata = next((n for n in package if n.tag.endswith("}metadata")), ())
    for node in metadata[:500]:
        if node.tag.startswith("{http://purl.org/dc/elements/1.1/}") and node.text:
            found.setdefault(node.tag.split("}")[1], []).append(node.text[:5000])
    first = {k: v[0] for k, v in found.items()}
    return {"title": first.get("title", ""), "author": ", ".join(found.get("creator", [])[:5]),
            "description": re.sub(r"<[^>]{0,200}>", " ", first.get("description", "")),
            "language": first.get("language", ""), "date": first.get("date", "")[:10], "tags": found.get("subject", [])}


def read_pmtiles(path):
    """The fixed 127-byte header of a PMTiles (version 3) map: the area it covers and how far it zooms."""
    with open(path, "rb") as f:
        head = f.read(127)
    if len(head) < 127 or head[:8] != b"PMTiles\x03":
        return {}
    box = [round(v / 1e7, 4) for v in struct.unpack_from("<4i", head, 102)]
    return {"box": box, "zoom": head[101], "description": f"West {box[0]}, south {box[1]}, east {box[2]}, north {box[3]}; "
                                                          f"detail to zoom {head[101]}"}


def read_sidecar(path):
    try:
        if os.path.islink(path + ".json") or os.path.getsize(path + ".json") > MAX_SIDECAR:
            return {}
        with open(path + ".json", encoding="utf-8") as f:
            said = json.load(f)
        return said if isinstance(said, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


READERS = {"pdf": read_pdf, "epub": read_epub, "pmtiles": read_pmtiles}


def later(mark):
    """The stamp of a file that could not be read: good for this hour, so that it is tried again, but not all the time."""
    return f"{mark}-retry{int(time.time() // 3600)}"


def describe(root, path, source, own_category, mark):
    """One catalogue entry for a stored file."""
    name = os.path.basename(path)
    ext = os.path.splitext(name)[1].lower().lstrip(".")
    said = {}
    readable = os.access(path, os.R_OK)
    if ext in READERS and readable:
        try:
            said = READERS[ext](path)
        except Unread:
            mark = later(mark)
        except Exception:       # noqa: BLE001 (a damaged or hostile file is still listed, by its name)
            said = {}
    if EMPTY_TITLE.match(str(said.get("title", "")).strip()):
        said["title"] = ""
    beside = read_sidecar(path)
    st = os.stat(path)
    item = {"path": os.path.relpath(path, root), "source": source, "kind": KIND_OF.get(ext, "document"), "format": ext,
            "size": st.st_size, "modified": time.strftime("%Y-%m-%d", time.localtime(st.st_mtime)), "stamp": mark}
    for field, limit in TEXT_FIELDS.items():
        item[field] = clean(beside.get(field), limit) or clean(said.get(field), limit)
    tags = beside.get("tags") if isinstance(beside.get("tags"), list) else said.get("tags") or []
    item["tags"] = [t for t in dict.fromkeys(clean(t, 60) for t in tags[:40]) if t][:20]
    item["title"] = item["title"] or title_from_name(name)
    item["category"] = item["category"] or own_category
    if not readable:
        item["unreadable"] = True
    for extra in ("pages", "box", "zoom"):
        if said.get(extra):
            item[extra] = said[extra]
    return item


def documents(root):
    """(path, folder) for each document: plain files of a known type. Links and hidden files are passed over."""
    top = os.path.join(root, "files")
    for folder, dirs, names in os.walk(top):        # (os.walk does not follow links to folders)
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(names):
            path = os.path.join(folder, name)
            ext = os.path.splitext(name)[1].lower().lstrip(".")
            if name.startswith(".") or ext not in KIND_OF or os.path.islink(path) or not os.path.isfile(path):
                continue
            try:
                path.encode("utf-8")
            except UnicodeEncodeError:
                continue        # a name that is not valid text cannot be linked to
            inside = os.path.relpath(folder, top)
            yield path, "" if inside == "." else inside.split(os.sep)[0]


def collections(root):
    """The collections, as the library's own index describes them."""
    try:
        with open(os.path.join(root, "library.xml"), "rb") as f:
            books = safe_xml(f.read(64 * 1024 * 1024)).iter("book")
        for book in books:
            name = os.path.basename(book.get("path", ""))
            path = os.path.join(root, name)
            if not name.endswith(".zim") or os.path.islink(path) or not os.path.isfile(path):
                continue
            count = book.get("articleCount", "")
            yield {"path": name, "source": "collection", "kind": "collection", "format": "zim", "size": os.path.getsize(path),
                   "modified": time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(path))), "stamp": "",
                   "title": clean(book.get("title"), 200) or title_from_name(name), "author": clean(book.get("creator"), 200),
                   "description": clean(book.get("description"), 600), "category": "Collections",
                   "language": clean(book.get("language"), 40), "date": clean(book.get("date"), 10), "tags": [],
                   "articles": int(count) if count.isascii() and count.isdigit() else 0}
    except (OSError, ValueError, ET.ParseError):
        return


def scan(root, before=(), so_far=None):
    """Everything stored, as a list. A file that has not changed since `before` is not read again.
    so_far(items) is called now and then during a long look, so that what is found need not wait for the end."""
    known = {i.get("path"): i for i in before if isinstance(i, dict)}
    items, told = [], time.monotonic()

    def add(path, source, category):
        nonlocal told
        try:
            mark, old = stamp(path), known.get(os.path.relpath(path, root))
            if old and old.get("stamp") in (mark, later(mark)):
                items.append(old)
                return
            items.append(describe(root, path, source, category, mark))
        except OSError:
            return              # it went away while being read
        if so_far and time.monotonic() - told > SHOW_EVERY:
            seen = {i["path"] for i in items}
            try:
                so_far(items + [i for i in before if i.get("path") not in seen])
            except OSError:
                pass            # it could not be kept on disk; the look goes on, and the end of it tries again
            told = time.monotonic()
    for path, folder in documents(root):
        if len(items) >= MAX_ITEMS:
            break
        add(path, "files", folder)
    maps = os.path.join(root, "maps")
    for name in sorted(os.listdir(maps)) if os.path.isdir(maps) else []:
        path = os.path.join(maps, name)
        if re.fullmatch(r"[a-z0-9][a-z0-9-]*\.pmtiles", name) and os.path.isfile(path) and not os.path.islink(path):
            add(path, "map", "Maps")
    items.extend(collections(root))
    return items
