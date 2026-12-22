"""The box's own index of the documents Kiwix cannot search, passage by passage, so that Ask can use them.

Most collections carry a full-text index and Kiwix searches it. Collections that are a shelf of PDFs do not,
and neither do people's own documents in the files/ folder. Those are read here: the text is taken out in the
background, cut into passages, and kept with its title and page in one SQLite file (FTS5, which is part of
Python). The file holds nothing that cannot be made again: it can be deleted at any time.
Standard library only; pdftotext (poppler) reads the PDFs, in a process of its own with limits.
"""
import ast
import html
import http.client
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from contextlib import closing

import retrieve

VERSION = "3"                   # raise when documents are read or cut differently, so that all are read again
PDFTOTEXT = "/usr/bin/pdftotext"
MAX_FILE = 400 * 1024 * 1024    # a larger document is left out, and said to be
MAX_TEXT = 40 * 1024 * 1024
MAX_DOCUMENTS = 20000
KEEP_FREE = 1024 * 1024 * 1024    # reading stops when the drive the index is on has less than this left
READ_SECONDS = 180              # the longest one PDF may take
MEMORY = 1024 * 1024 * 1024     # the most memory reading one PDF may take
LOOK_EVERY = 600                # seconds between looks for new, changed and removed documents
GIVE_UP = 5                     # looks in which the library does not hand a document over before it is listed as unread
RETRY_AFTER = 6 * 3600          # a document that could not be read is tried again after this
TEXT_TYPES = ("txt", "md")
SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (id INTEGER PRIMARY KEY, key TEXT UNIQUE, stamp TEXT, title TEXT, link TEXT,
                                      pages INTEGER, first INTEGER, last INTEGER, state TEXT, tried REAL);
CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts5(title, text, document UNINDEXED, page UNINDEXED, tokenize='porter unicode61');
"""


class Later(Exception):
    """The library did not hand the document over this time. What is known about it stands; it is tried again soon."""


class Unread(Exception):
    """A document's text could not be taken out. The message is shown to people."""


def paragraphs(text):
    """Plain text as paragraphs: lines joined, words split over a line end put back together."""
    text = re.sub(r"[^\S\n]|[\ufffd\x00-\x09\x0b-\x1f\x7f]", " ", text.replace("\r\n", "\n"))      # some PDFs have no proper spaces
    text = re.sub(r"(\w)-\n[ \t]*([a-z])", r"\1\2", text)
    return [p for p in (" ".join(block.split()) for block in re.split(r"\n[ \t]*\n", text)) if p]


HEADING = re.compile(r"^[ \t]{0,40}(?=[A-Z])(?=[^a-z\n]{0,80}[A-Z]{4})[A-Z][A-Z0-9 ,;:'()/&\-]{3,70}[ \t]{0,40}$", re.M)
WARNING = re.compile(r"\s*(?:WARNING|CAUTION|DANGER|NOTE|NEVER|ALWAYS|DO NOT|IMPORTANT)\b")      # belongs to what is around it


def sections(text):
    """A page in parts that each start at a heading in capitals, so that the end of one subject is not read as part of
    the next: "treat scorpion stings as a spider's bite", then SNAKEBITES, became advice about snakes."""
    starts = [0, *(m.start() for m in HEADING.finditer(text) if m.start() and not WARNING.match(m[0])), len(text)]
    out = []
    for part in (text[a:b] for a, b in zip(starts, starts[1:]) if text[a:b].strip()):
        if out and len(out[-1].split()) < 12:       # headings that follow one another stay together, and with their text
            out[-1] += "\n" + part
        else:
            out.append(part)
    if len(out) > 1 and len(out[-1].split()) < 12:  # too short to stand alone, too important to lose
        last = out.pop()
        out[-1] += "\n" + last
    return out


# Pages about birth use the words of every emergency. They come after the others unless birth was asked about, which a
# baby that chokes is not. One passing mention does not make a page one of them.
BIRTH = re.compile(r"\b(?:births?|birthing|childbirth|placenta|midwi\w+|womb|pregnan\w*|labou?r|miscarr\w*|abortion|menstrua\w*|"
                   r"uter\w+|vagina\w*|breastfe\w+|(?:deliver\w*|having) (?:a |the )?baby)\b", re.I)

ASKS_BIRTH = re.compile(BIRTH.pattern + r"|\bpost-?\s?partum\b|\bafter (?:the |a |her |my )?delivery\b"
                        r"|\bwaters? (?:has |have |just )?bro(?:ke|ken)\b|\bbaby(?: is|'s)? (?:coming|on the way)\b"
                        r"|\bcontractions\b|\bcrowning\b", re.I)


def about_birth(passage):
    return len({word.lower() for word in BIRTH.findall(passage["title"] + " " + passage["text"])}) >= 2


# Bleach for cleaning is many times stronger than bleach for drinking water. Where the question is what to drink,
# passages that are only about cleaning come last.
DRINK = re.compile(r"\b(?:bleach|chlorine|water)\b.*\b(?:safe|drink\w*|potable)\b|\bdrinking water\b|\bpurify\w*\b.*\bwater\b", re.I)
STRONG = re.compile(r"\bstrong (?:and effective )?disinfectant\b", re.I)          # whatever else it says it is good for
CLEANING = re.compile(r"\b(?:disinfect\w* (?:of )?(?:\w+ )?(?:surfaces|utensils|floors|equipment|instruments)|"
                      r"clean\w* (?:\w+ )?(?:surfaces|utensils|floors)|utensils|floors|laundry|corpses?|mopp?ing)\b", re.I)
TO_DRINK = re.compile(r"\b(?:treat(?:ing)? (?:the )?water|purif\w+|drink\w*|potable)\b", re.I)


def only_cleaning(passage):
    text = passage["text"]
    return bool(STRONG.search(text) or CLEANING.search(text) and not TO_DRINK.search(text))


COMBINED = re.compile(r"\+|clav|augmentin|sulfameth|\w/\w", re.I)       # the question names a combination

# What people say, and what the manuals call it.
ALSO = ((re.compile(r"\bbleed(?!.*\b(?:radiator|brake|boiler|valve|line)s?\b)", re.I), ("wound", "pressure", "dressing", "tourniquet")),
        (re.compile(r"\bchok(?:e|ed|ing)\b", re.I), ("airway", "obstructed", "thrusts", "abdominal")),
        (re.compile(r"\bcpr\b|\bheart (?:has )?stopp|\bnot breathing|\bpulse\b", re.I), ("resuscitation", "compressions", "airway")),
        (DRINK, ("purify", "treat")))


def only_combined(passage, words):
    """Does the passage speak of a medicine only as part of another one ("amoxicillin+clavulanic acid")?"""
    for word in words:
        name = re.escape(word)
        part = rf"\b{name}\s?\+|\+\s?{name}\b|\bof {name}(?: component)?/dose|\b{name} component"
        if re.search(part, passage["text"], re.I):
            alone = re.sub(part + rf"|\bof {name}\b", " ", passage["text"], flags=re.I)
            if not re.search(rf"\b{name}\b", alone, re.I):
                return True
    return False


def prose(passage):
    """Is it something to read? Tables of contents and indexes match many questions and answer none. A table of
    doses or processing times is nearly half figures, and is what some questions are about: that stays."""
    tokens = passage.split()
    wordy = sum(1 for t in tokens if re.search(r"[A-Za-z]{2}", t))
    return len(tokens) >= 6 and wordy >= 0.35 * len(tokens) and not re.search(r"(?:\. ?){6}|_{6}", passage)


def pdf_pages(path):
    """The text of each page of a PDF."""
    if not os.access(PDFTOTEXT, os.X_OK):
        raise Unread("the PDF reader is not installed")
    limits = ["prlimit", f"--as={MEMORY}", f"--fsize={MAX_TEXT}"] if shutil.which("prlimit") else []
    with tempfile.NamedTemporaryFile(suffix=".txt") as out:
        try:
            done = subprocess.run([*limits, "nice", "-n", "19", PDFTOTEXT, "-q", "-enc", "UTF-8", path, out.name],   # noqa: S603, S607
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=READ_SECONDS, check=False)
        except subprocess.TimeoutExpired as err:
            raise Unread("it took too long to read") from err
        with open(out.name, encoding="utf-8", errors="replace") as f:
            text = f.read(MAX_TEXT)
    if done.returncode and not text.strip():
        raise Unread("it is damaged or protected")
    pages = text.split("\f")
    return pages[:-1] if len(pages) > 1 else pages


def epub_text(path):
    """The chapters of an EPUB, as paragraphs."""
    out, left = [], MAX_TEXT
    try:
        with zipfile.ZipFile(path) as book:
            for info in book.infolist()[:5000]:
                if not info.filename.lower().endswith((".xhtml", ".html", ".htm")) or left <= 0:
                    continue
                with book.open(info) as f:
                    data = f.read(left)
                left -= len(data)
                out += retrieve.html_to_paragraphs(data.decode("utf-8", "replace"))
    except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, ValueError, EOFError) as err:
        raise Unread("it is damaged or protected") from err
    return out


def cut(path, kind):
    """(page or 0, passage) for everything worth finding in a document, and how many pages it has."""
    if kind == "pdf":
        pages = [(n, paragraphs(part)) for n, text in enumerate(pdf_pages(path), 1) for part in sections(text) or [""]]
    elif kind == "epub":
        pages = [(0, epub_text(path))]
    else:
        with open(path, encoding="utf-8", errors="replace") as f:
            pages = [(0, paragraphs(part)) for part in sections(f.read(MAX_TEXT)) or [""]]
    if not any(blocks for _, blocks in pages):
        raise Unread("it has no text, only pictures of pages" if kind == "pdf" else "it has no text")
    found = [(n, p) for n, blocks in pages for p in retrieve.passages(blocks) if prose(p)]
    return found, pages[-1][0] if kind == "pdf" and pages else 0


class Full(Exception):
    """The drive the index is on is nearly full."""


class Index:
    """The index file, what is waiting to be read into it, and the search."""

    def __init__(self, path, library, files_api="", files_dir="", busy=lambda: False):
        self.path, self.library, self.files_api, self.files_dir, self.busy = path, library.rstrip("/"), files_api, files_dir, busy
        self.waiting, self.problem, self.stop, self.silent = 0, "", threading.Event(), []
        self.missed, self.damaged = {}, False        # how often the library did not hand over each document
        self.resting = {}                           # those it kept failing to, and when to ask for them again

    def connect(self):
        db = sqlite3.connect(self.path, timeout=20)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            if db.execute("PRAGMA user_version").fetchone()[0] != int(VERSION):
                db.executescript("DROP TABLE IF EXISTS documents; DROP TABLE IF EXISTS passages;" + SCHEMA
                                 + f"PRAGMA user_version={int(VERSION)};")
        except sqlite3.DatabaseError:
            db.close()
            raise
        return db

    def open(self):
        """The index, made afresh if the file is damaged: everything in it can be read again."""
        try:
            return self.connect()
        except sqlite3.OperationalError:            # busy, or the drive is full: not a reason to throw it away
            raise
        except sqlite3.DatabaseError:
            self.discard()
            return self.connect()

    def discard(self):
        for extra in ("", "-wal", "-shm"):
            if os.path.exists(self.path + extra):
                os.remove(self.path + extra)

    # ---- what there is to read

    def fetch(self, address, limit):
        with urllib.request.urlopen(address, timeout=60) as r:   # noqa: S310 - the box's own services
            data = r.read(limit + 1)
        if len(data) > limit:
            raise Unread("it is too large")
        return data

    def shelves(self):
        """Documents in the collections that are a shelf of files: they have no index of their own, and a list called
        database.js. Yields nothing for a collection Kiwix can search."""
        catalog = self.fetch(self.library + "/catalog/v2/entries?count=-1", 32 * 1024 * 1024).decode("utf-8", "replace")
        for entry in re.findall(r"<entry>.*?</entry>", catalog, re.S):
            book = re.search(r'<link type="text/html" href="(/content/[^"]+)"', entry)
            if not book or "_ftindex:yes" in entry:
                continue
            try:
                listing = self.fetch(f"{self.library}{book[1]}/database.js", 16 * 1024 * 1024).decode("utf-8", "replace")
                rows = ast.literal_eval(listing[listing.index("["):listing.rindex("]") + 1])
            except urllib.error.HTTPError as err:
                err.close()
                if err.code == 404:
                    continue                        # not a shelf of files
                raise
            except (ValueError, SyntaxError, MemoryError, RecursionError):
                self.silent.append(book[1] + "/")   # a list that cannot be read is not an empty shelf
                continue
            shelf = re.search(r"<title>(.*?)</title>", entry, re.S)
            shelf = " ".join(html.unescape(shelf[1]).split())[:80] if shelf else ""
            for row in rows if isinstance(rows, list) else []:
                names = row.get("fp") if isinstance(row, dict) else None
                for name in names if isinstance(names, list) else []:
                    kind = name.rsplit(".", 1)[-1].lower() if isinstance(name, str) else ""
                    if kind in ("pdf", "epub", *TEXT_TYPES) and ".." not in name.split("/"):
                        link = f"{book[1]}/files/{urllib.parse.quote(name)}"
                        title = " ".join(str(row.get("ti") or name).encode("utf-8", "replace").decode().split())[:200]
                        if shelf and len(title.split()) < 3:        # "Part 4" says nothing without the shelf it is on
                            title = f"{title} ({shelf})"
                        yield link, {"stamp": "", "title": title, "link": link, "kind": kind, "path": ""}

    def own_documents(self):
        """People's own documents, as the Files page lists them."""
        if not self.files_api or not self.files_dir:
            return
        listing = json.loads(self.fetch(self.files_api, 64 * 1024 * 1024))
        root = os.path.realpath(self.files_dir)
        for item in listing.get("items", []):
            path, kind = str(item.get("path", "")), str(item.get("format", "")).lower()
            if not path.startswith("files/") or kind not in ("pdf", "epub", *TEXT_TYPES):
                continue
            full = os.path.realpath(os.path.join(root, path[len("files/"):]))
            if full.startswith(root + os.sep):
                yield path, {"stamp": str(item.get("stamp", "")), "title": str(item.get("title") or os.path.basename(path))[:200],
                             "link": "/files/data/" + urllib.parse.quote(path[len("files/"):]), "kind": kind, "path": full}

    # ---- keeping up with it

    def sync(self):
        """One look: read what is new or changed, forget what is gone. What could not be listed is left as it was."""
        wanted, whole, self.silent = {}, True, []
        for source in (self.shelves, self.own_documents):
            try:
                for key, document in source():
                    if len(wanted) < MAX_DOCUMENTS:
                        wanted[key] = document
            except (OSError, http.client.HTTPException, ValueError, TypeError, AttributeError, RecursionError, Unread):
                whole = False
        with closing(self.open()) as db:
            self.damaged = False                    # a search may have looked before there was anything to look in
            known = {row[0]: row[1:] for row in db.execute("SELECT key, stamp, state, tried, title, id, first, last FROM documents")}
            if whole:
                gone = [row[4:] for key, row in known.items() if key not in wanted and not key.startswith(tuple(self.silent))]
                with db:
                    for row in gone:
                        self.forget(db, *row)
            added, missed, now = 0, 0, time.time()
            todo = [key for key, d in wanted.items() if key not in known or known[key][0] != d["stamp"] or known[key][3] != d["title"]
                    or (known[key][1] != "read" and not 0 <= now - known[key][2] < RETRY_AFTER)]
            todo = [key for key in todo if self.resting.get(key, 0) <= time.monotonic()]
            todo.sort(key=lambda key: self.missed.get(key, 0))      # what keeps failing waits behind what may not
            for n, key in enumerate(todo):
                self.waiting = len(todo) - n
                while self.busy() and not self.stop.wait(1):       # someone is waiting for an answer: that comes first
                    pass
                if self.stop.is_set():
                    break
                if shutil.disk_usage(os.path.dirname(self.path) or ".").free < KEEP_FREE:
                    raise Full
                try:
                    added += self.read(db, key, wanted[key])
                    self.missed.pop(key, None)
                    missed = 0
                except Later:
                    self.missed[key] = self.missed.get(key, 0) + 1
                    if self.missed[key] >= GIVE_UP:
                        self.missed.pop(key)
                        self.resting[key] = time.monotonic() + RETRY_AFTER
                        if key not in known:
                            self.note(db, key, wanted[key], "the library does not hand it over")
                    whole, missed = False, missed + 1
                    if missed >= 3:                 # not this document: the library is away
                        break
            self.waiting = 0
            if added:
                with db:
                    db.execute("INSERT INTO passages(passages) VALUES ('optimize')")
        return whole

    @staticmethod
    def forget(db, number, first, last):
        db.execute("DELETE FROM passages WHERE rowid BETWEEN ? AND ?", (first, last))      # by number: any other way reads the whole index
        db.execute("DELETE FROM documents WHERE id = ?", (number,))

    @staticmethod
    def note(db, key, document, state):
        with db:
            db.execute("INSERT INTO documents(key, stamp, title, link, pages, first, last, state, tried) VALUES (?,?,?,?,0,0,-1,?,?)",
                       (key, document["stamp"], document["title"], document["link"], state, time.time()))

    def read(self, db, key, document):
        """Reads one document into the index, and says how many passages it gave."""
        found, pages, state = [], 0, "read"
        try:
            if document["path"]:
                if os.path.getsize(document["path"]) > MAX_FILE:
                    raise Unread("it is too large")
                found, pages = cut(document["path"], document["kind"])
            else:
                with tempfile.NamedTemporaryFile(suffix="." + document["kind"]) as f:
                    self.copy(self.library + document["link"], f)
                    f.flush()
                    found, pages = cut(f.name, document["kind"])
        except Unread as err:
            state = str(err)
        except (Later, sqlite3.Error):
            raise
        except Exception:           # whatever a damaged file makes a reader do, the documents after it are still read
            state = "it could not be read"
        with db:                    # the old passages stay until the new ones are in
            old = db.execute("SELECT id, first, last FROM documents WHERE key = ?", (key,)).fetchone()
            if old:
                self.forget(db, *old)
            first = db.execute("SELECT coalesce(max(rowid), 0) + 1 FROM passages").fetchone()[0]
            row = db.execute("INSERT INTO documents(key, stamp, title, link, pages, first, last, state, tried) VALUES (?,?,?,?,?,?,?,?,?)",
                             (key, document["stamp"], document["title"], document["link"], pages, first,
                              first + len(found) - 1, state, time.time()))
            db.executemany("INSERT INTO passages(rowid, title, text, document, page) VALUES (?,?,?,?,?)",
                           [(first + n, document["title"], text, row.lastrowid, page) for n, (page, text) in enumerate(found)])
        return len(found)

    @staticmethod
    def copy(address, f):
        size = 0
        try:
            with urllib.request.urlopen(address, timeout=60) as r:   # noqa: S310 - the box's own library
                while block := r.read(1024 * 1024):
                    size += len(block)
                    if size > MAX_FILE:
                        raise Unread("it is too large")
                    f.write(block)
        except urllib.error.HTTPError as err:
            err.close()
            if err.code in (404, 410):
                raise Unread("it is not in the collection") from err
            raise Later from err
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError) as err:
            raise Later from err

    def run(self):
        """For a thread of its own."""
        while not self.stop.is_set():
            whole = False
            try:
                if self.damaged:                            # found by a search
                    self.discard()
                    self.damaged = False
                whole = self.sync()
                self.problem = ""
            except Full:
                self.waiting, self.problem, whole = 0, "the drive is nearly full", True
            except Exception as err:        # this thread has to outlive anything a document or a drive does
                self.waiting, self.problem = 0, type(err).__name__
                if type(err) is sqlite3.DatabaseError:      # damaged, however far in: made again from the documents
                    self.damaged = True
            self.stop.wait(LOOK_EVERY if whole else 30)

    # ---- using it

    def search(self, question, limit=12):
        """The passages that match a question best, as candidates for retrieve.rank. Nothing if there is no index."""
        key = list(dict.fromkeys(retrieve.words(question)))[:16]
        if not key or not self.path or not os.path.exists(self.path):
            return []
        birth = bool(ASKS_BIRTH.search(question))
        if not birth:
            key += [word for said, words in ALSO if said.search(question) for word in words if word not in key]
        match = " OR ".join(f'"{word}"' for word in key)
        try:
            with closing(sqlite3.connect(f"file:{urllib.parse.quote(self.path)}?mode=ro", uri=True, timeout=5)) as db:
                rows = db.execute("SELECT f.title, f.text, f.page, d.link FROM (SELECT title, text, page, document, "
                                  "bm25(passages, 2.0, 1.0) AS score FROM passages WHERE passages MATCH ? ORDER BY score LIMIT ?) f "
                                  "JOIN documents d ON d.id = f.document ORDER BY f.score",
                                  (match, limit * (4 if birth else 20))).fetchall()
        except sqlite3.Error as err:
            self.damaged = self.damaged or type(err) is sqlite3.DatabaseError or "no such table" in str(err)
            self.problem = type(err).__name__           # shown on the page: a search that fails must not look like finding nothing
            return []
        found = {}                  # the same document is often on two shelves: once is enough
        for title, text, page, link in rows:
            found.setdefault(" ".join(retrieve.words(text)[:40]),
                             {"title": title, "text": text, "page": page, "link": link + (f"#page={page}" if page else ""), "lead": False})
        hits = list(found.values())
        if not birth:
            hits.sort(key=about_birth)
        if DRINK.search(question):
            hits.sort(key=only_cleaning)
        if not COMBINED.search(question):
            hits.sort(key=lambda p: only_combined(p, retrieve.words(question)))
        return hits[:limit]

    def find(self, said, limit=40):
        """For a person looking for words, not asking a question: every page with all of them, best first, with the words marked
        (\x02 before, \x03 after). The last word may be unfinished, since this runs while someone types."""
        terms = re.findall(r"\w+", said)[:12]
        if not terms or not self.path or not os.path.exists(self.path):
            return []
        last, rows = terms.pop(), []
        # The index holds the stems of words ("boil" for "boiling"), which half a word ("boili") may not match: then a letter less.
        for end in range(len(last), max(len(last) - 4, min(3, len(last)) - 1), -1):
            words = " AND ".join(f'"{t}"' for t in [*terms, last[:end]]) + ("*" if end > 2 else "")
            try:
                with closing(sqlite3.connect(f"file:{urllib.parse.quote(self.path)}?mode=ro", uri=True, timeout=5)) as db:
                    rows = db.execute("SELECT d.title, d.link, passages.page, snippet(passages, 1, char(2), char(3), '\u2026', 28) "
                                      "FROM passages JOIN documents d ON d.id = passages.document WHERE passages MATCH ? "
                                      "ORDER BY rank LIMIT ?", (f"text : ({words})", limit * 3)).fetchall()
            except sqlite3.Error as err:
                self.problem = type(err).__name__
                return []
            if rows:
                break
        found = {}                  # the same document is often on two shelves: once is enough
        for title, link, page, text in rows:
            found.setdefault((page, text), {"title": title, "link": link, "page": page, "text": text})
        return list(found.values())[:limit]

    def summary(self):
        """For the page: how much is searched, and what could not be read."""
        out = {"documents": 0, "pages": 0, "waiting": self.waiting, "unread": [], "unreadable": 0, "problem": self.problem}
        if not self.path or not os.path.exists(self.path):
            return out
        try:
            with closing(sqlite3.connect(f"file:{urllib.parse.quote(self.path)}?mode=ro", uri=True, timeout=5)) as db:
                out["documents"], out["pages"] = db.execute(
                    "SELECT count(*), coalesce(sum(pages), 0) FROM documents WHERE state = 'read'").fetchone()
                out["unreadable"] = db.execute("SELECT count(*) FROM documents WHERE state != 'read'").fetchone()[0]
                out["unread"] = [{"title": t, "why": s}
                                 for t, s in db.execute(
                                     "SELECT title, state FROM documents WHERE state != 'read' ORDER BY title LIMIT 200")]
        except sqlite3.Error:
            pass
        return out
