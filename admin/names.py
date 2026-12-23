"""Search inside the saved maps: every name in a map file (streets, places, parks, water), read from the map itself.

    python3 -I names.py <area.pmtiles> <index>      builds one area's index (run by the console, in the background)

The map files are PMTiles archives of vector tiles (Mapbox Vector Tile, a protocol buffer). Only what is needed is
read: names, kinds and one position each, from the most detailed level. Standard library only.
"""
import math
import os
import re
import resource
import sqlite3
import struct
import sys
import time
import unicodedata
import zlib
from pathlib import Path

FORMAT = "2"                         # changes when an index made by an older version is no good
LAYERS = {"places", "pois", "roads", "water", "earth"}
MAX_TILE = 40_000_000                # bytes, unpacked: far above any real tile
MAX_DIRECTORY = 200_000_000
WORDS = 6
SHORT = {"st": ("street", "saint"), "rd": ("road",), "ave": ("avenue",), "av": ("avenue",), "dr": ("drive",), "ln": ("lane",),
         "blvd": ("boulevard",), "hwy": ("highway",), "ct": ("court",), "pl": ("place",), "sq": ("square",), "pkwy": ("parkway",),
         "mt": ("mount", "mountain"), "ft": ("fort",), "saint": ("st",), "mount": ("mt",), "fort": ("ft",),
         "n": ("north",), "s": ("south",), "e": ("east",), "w": ("west",)}

# Apostrophes, and letters with no plain form. The map page (FOLD in maps/index.html) has the same letters.
PLAIN = str.maketrans({"'": None, "’": None, "ł": "l", "ø": "o", "đ": "d", "ı": "i", "æ": "ae", "œ": "oe", "ð": "d", "þ": "th"})


class BadMap(Exception):
    """The file is not a map this can read."""


def varint(data, at):
    value = shift = 0
    while True:
        byte = data[at]
        at += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, at
        shift += 7
        if shift > 63:
            raise BadMap("a number is too long")


def fields(data, at, end):
    """The fields of one protocol buffer message: (number, value), where text and messages are (start, end)."""
    while at < end:
        key, at = varint(data, at)
        kind = key & 7
        if kind == 0:
            value, at = varint(data, at)
        else:
            if kind == 2:
                size, at = varint(data, at)
            elif kind in (1, 5):
                size = 8 if kind == 1 else 4
            else:
                raise BadMap("an unknown field")
            value = (at, at + size)
            at += size
            if at > end:
                raise BadMap("a field runs past its end")
        yield key >> 3, value


def unpack(data, how, limit):
    if how == 1:
        return data
    if how != 2:
        raise BadMap("compressed in a way this cannot read")
    out = zlib.decompressobj(16 + zlib.MAX_WBITS)
    data = out.decompress(data, limit)
    if not out.eof:
        raise BadMap("a part is cut short, or too large")
    return data


def directory(data):
    count, at = varint(data, 0)
    if count > len(data):
        raise BadMap("a directory is damaged")
    columns = []
    for _ in range(4):
        column = []
        for _ in range(count):
            value, at = varint(data, at)
            column.append(value)
        columns.append(column)
    tile = offset = 0
    for i, (step, run, length, where) in enumerate(zip(*columns, strict=True)):
        tile += step
        offset = offset + columns[2][i - 1] if where == 0 and i else where - 1
        yield tile, run, length, offset


def position(tile, zoom):
    """The column and row of a tile from its number: tiles are numbered along a Hilbert curve."""
    tile -= (4 ** zoom - 1) // 3
    x = y = 0
    side = 1
    while side < 1 << zoom:
        rx = 1 & (tile // 2)
        ry = 1 & (tile ^ rx)
        if ry == 0:
            if rx == 1:
                x, y = side - 1 - x, side - 1 - y
            x, y = y, x
        x += side * rx
        y += side * ry
        tile //= 4
        side *= 2
    return x, y


def tiles(file):
    """Every tile of the most detailed level: (column, row, level, data)."""
    head = file.read(127)
    if len(head) < 127 or head[:7] != b"PMTiles" or head[7] != 3 or head[99] != 1:
        raise BadMap("not a map of the expected kind")
    root, root_size, _, _, leaves, _, data, _ = struct.unpack("<8Q", head[8:72])
    inner, how, zoom = head[97], head[98], head[101]
    if zoom > 16:
        raise BadMap("more detail than any map this box keeps")
    first, last = (4 ** zoom - 1) // 3, (4 ** (zoom + 1) - 1) // 3

    def walk(offset, size, depth):
        file.seek(offset)
        for tile, run, length, where in list(directory(unpack(file.read(size), inner, MAX_DIRECTORY))):
            if run == 0:
                if depth > 3:
                    raise BadMap("its directory goes too deep")
                yield from walk(leaves + where, length, depth + 1)
            else:
                if max(tile, first) < min(tile + run, last):      # a run is one tile repeated (open sea): once is enough
                    yield max(tile, first), length, data + where

    for number, length, where in walk(root, root_size, 0):
        file.seek(where)
        yield (*position(number, zoom), zoom, unpack(file.read(length), how, MAX_TILE))


def middle(data, start, end, kind):
    """One point of a shape: the point itself (kind 1), the middle one of a line's (2), or the middle of an outline (3)."""
    x = y = 0
    points = []
    at = start
    while at < end:
        command, at = varint(data, at)
        if command & 7 == 7:
            continue
        for _ in range(command >> 3):
            dx, at = varint(data, at)
            dy, at = varint(data, at)
            x += (dx >> 1) ^ -(dx & 1)
            y += (dy >> 1) ^ -(dy & 1)
            points.append((x, y))
            if kind == 1:
                return x, y
    if kind == 3 and points:
        xs, ys = zip(*points, strict=True)
        return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    return points[len(points) // 2] if points else None


def text_of(data, span):
    for number, value in fields(data, *span):
        if number == 1:
            return data[value[0]:value[1]].decode("utf-8", "replace")
    return ""


def named(tile):
    """(layer, name, other name, kind, x, y) for everything with a name in one tile; x and y go from 0 to 1."""
    for number, span in fields(tile, 0, len(tile)):
        if number != 3:
            continue
        layer, keys, values, features, extent = "", [], [], [], 4096
        for part, value in fields(tile, *span):
            if part == 1:
                layer = tile[value[0]:value[1]].decode("utf-8", "replace")
            elif part == 2:
                features.append(value)
            elif part == 3:
                keys.append(tile[value[0]:value[1]])
            elif part == 4:
                values.append(value)
            elif part == 5:
                extent = value or 4096
        if layer not in LAYERS or b"name" not in keys:
            continue
        wanted = {keys.index(k): k for k in (b"name", b"name:en", b"kind", b"kind_detail") if k in keys}
        for feature in features:
            found, shape, shape_kind = {}, None, 0
            for part, value in fields(tile, *feature):
                if part == 2:
                    at, end = value
                    while at < end:
                        key, at = varint(tile, at)
                        which, at = varint(tile, at)
                        if key in wanted:
                            found[wanted[key]] = values[which]
                elif part == 3:
                    shape_kind = value
                elif part == 4:
                    shape = value
            if b"name" not in found or not shape:
                continue
            name = " ".join(text_of(tile, found[b"name"]).split())[:120]
            where = middle(tile, *shape, shape_kind)
            if not name or not where:
                continue
            english = " ".join(text_of(tile, found[b"name:en"]).split())[:120] if b"name:en" in found else ""
            kind = text_of(tile, found[b"kind"]) if b"kind" in found else ""
            if layer == "places" and b"kind_detail" in found:
                kind = text_of(tile, found[b"kind_detail"]) or kind
            kind = kind.replace("_", " ")[:40]
            yield layer, name, english if english != name else "", kind, where[0] / extent, where[1] / extent


def fold(text):
    """Without capitals and accents, and with spaces for punctuation, so that "St. Mary's" and "st marys" meet."""
    text = unicodedata.normalize("NFKD", text.casefold()).translate(PLAIN)
    return " ".join(re.findall(r"\w+", "".join(c for c in text if not unicodedata.combining(c))))


def stamp(path):
    about = os.stat(path)
    return f"{FORMAT} {about.st_size} {about.st_mtime_ns}"


def build(source, target):
    mark = stamp(source)
    new = Path(f"{target}.new")
    new.unlink(missing_ok=True)
    db = sqlite3.connect(new)
    db.executescript("""PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA cache_size=-32000;
        CREATE TABLE about(stamp TEXT, zoom INTEGER);
        CREATE TABLE seen(folded TEXT, layer TEXT, y INTEGER, x INTEGER, PRIMARY KEY(folded, layer, y, x)) WITHOUT ROWID;
        CREATE TABLE names(id INTEGER PRIMARY KEY, name TEXT, folded TEXT, kind TEXT, layer TEXT, lat REAL, lon REAL);
        CREATE VIRTUAL TABLE words USING fts5(folded, other, kind, content='', prefix='2 3 4');""")
    zoom = 0
    with open(source, "rb") as file:
        for column, row, zoom, tile in tiles(file):          # noqa: B007, B020  (the level is the same for all)
            side = 1 << zoom
            for layer, name, english, kind, x, y in named(tile):
                lon = (column + x) / side * 360 - 180
                lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (row + y) / side))))
                # A street is in pieces, and things near an edge are in two tiles. One of each name is kept: about every
                # ten kilometres for a street or a river, every kilometre for anything else.
                cell = 10 if layer in ("roads", "water") else 100
                folded = fold(name)
                spot = (folded, layer, math.floor(lat * cell), math.floor(lon * cell))
                if not folded or not db.execute("INSERT OR IGNORE INTO seen VALUES(?,?,?,?)", spot).rowcount:
                    continue
                at = db.execute("INSERT INTO names(name, folded, kind, layer, lat, lon) VALUES(?,?,?,?,?,?)",
                                (name, folded, kind, layer, round(lat, 5), round(lon, 5))).lastrowid
                db.execute("INSERT INTO words(rowid, folded, other, kind) VALUES(?,?,?,?)",
                           (at, folded, fold(english), kind if layer in ("pois", "water") else ""))
    db.execute("DROP TABLE seen")
    db.execute("INSERT INTO about VALUES(?,?)", (mark, zoom))
    db.execute("INSERT INTO words(words) VALUES('optimize')")
    count = db.execute("SELECT count(*) FROM names").fetchone()[0]
    db.commit()
    db.execute("VACUUM")
    db.close()
    with open(new, "rb") as file:            # on the drive before it takes its name, so a power cut leaves no half-written index
        os.fsync(file.fileno())
    os.replace(new, target)
    return count


def is_current(source, index):
    """Was this index made from this map, by this version?"""
    try:
        db = sqlite3.connect(f"file:{index}?mode=ro", uri=True)
        try:
            return db.execute("SELECT stamp FROM about").fetchone() == (stamp(source),)
        finally:
            db.close()
    except (OSError, sqlite3.Error):
        return False


def question(text):
    """What was typed, as a search: every word has to start a word of the name (or of its kind, such as "pharmacy")."""
    words = fold(text[:100]).split()[:WORDS]
    if not words or len("".join(words)) < 2:
        return "", ""
    return " AND ".join("(" + " OR ".join(f'"{w}"*' for w in (word, *SHORT.get(word, ()))) + ")" for word in words), " ".join(words)


def find(index, text, lat, lon, most=200, seconds=2.0):
    """The names that match: the name (or kind of place) as typed first, then names that start with it, then the rest; nearest first."""
    match, plain = question(text)
    if not match:
        return []
    longer = " ".join(SHORT.get(w, (w,))[0] for w in plain.split())
    squeeze = math.cos(math.radians(max(-85.0, min(85.0, lat)))) ** 2
    db = sqlite3.connect(f"file:{index}?mode=ro", uri=True)
    end = time.monotonic() + seconds
    db.set_progress_handler(lambda: time.monotonic() > end, 20000)
    try:
        rows = db.execute("""SELECT n.name, n.kind, n.layer, n.lat, n.lon,
                CASE WHEN n.folded IN (?1, ?2) OR (n.kind = ?1 AND n.layer = 'pois') THEN 0 WHEN substr(n.folded, 1, length(?1)) = ?1
                     OR substr(n.folded, 1, length(?2)) = ?2 THEN 1 ELSE 2 END AS how,
                (n.lat - ?3) * (n.lat - ?3) + (n.lon - ?4) * (n.lon - ?4) * ?5 AS far
            FROM words JOIN names AS n ON n.id = words.rowid WHERE words MATCH ?6 ORDER BY how, far LIMIT ?7""",
                          (plain, longer, lat, lon, squeeze, match, most)).fetchall()
    except sqlite3.OperationalError as e:
        if "interrupted" not in str(e):
            raise
        return []                             # out of time
    finally:
        db.close()
    return [{"name": r[0], "kind": r[1], "layer": r[2], "lat": r[3], "lon": r[4], "how": r[5], "far": r[6]} for r in rows]


def tidy(rows, most=10):
    """The best of what one or more areas found. A river comes once in fifty kilometres or so, three times at
    most (two creeks far apart can have one name), and a town, its boundary, and the same thing in another area once."""
    kept = []
    for row in sorted(rows, key=lambda r: (r["how"], r["far"])):
        same = [k for k in kept if fold(k["name"]) == fold(row["name"])]
        same = [k for k in same if k["layer"] == row["layer"] or "places" in (k["layer"], row["layer"])]
        water = row["layer"] == "water"
        if water and sum(k["layer"] == "water" for k in same) == 3:
            continue                                       # a long river does not fill the list
        for other in same:
            apart = 0.5 if water and other["layer"] == "water" else 0.03
            if abs(other["lat"] - row["lat"]) < apart and abs(other["lon"] - row["lon"]) < apart * 1.3:
                break
        else:
            kept.append(row)
        if len(kept) == most:
            break
    return [{k: r[k] for k in ("name", "kind", "layer", "lat", "lon")} for r in kept]


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))       # a damaged file must not take the box's memory
    try:
        print(build(sys.argv[1], sys.argv[2]))
    except (BadMap, IndexError, struct.error, zlib.error, MemoryError, OSError, sqlite3.Error, ValueError, TypeError, OverflowError) as e:
        Path(f"{sys.argv[2]}.new").unlink(missing_ok=True)
        sys.exit(f"{sys.argv[1]} cannot be read: {type(e).__name__}: {e}")
