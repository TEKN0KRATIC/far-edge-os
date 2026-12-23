"""Search inside the saved maps (admin/names.py), with a small map made here."""
import gzip
import importlib.util
import math
import re
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROGRAM = ROOT / "admin" / "names.py"
spec = importlib.util.spec_from_file_location("names", PROGRAM)
names = importlib.util.module_from_spec(spec)
spec.loader.exec_module(names)
ZOOM = 12


def number(value):
    out = b""
    while value > 127:
        out += bytes([value & 127 | 128])
        value >>= 7
    return out + bytes([value])


def message(field, data):
    return number(field << 3 | 2) + number(len(data)) + data


def spot(lat, lon):
    side = 2 ** ZOOM
    x = (lon + 180) / 360 * side
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * side
    return int(x), int(y), int((x % 1) * 4096), int((y % 1) * 4096)


def tile_number(x, y):
    at = (4 ** ZOOM - 1) // 3
    side = 2 ** (ZOOM - 1)
    while side:
        rx, ry = int(bool(x & side)), int(bool(y & side))
        at += side * side * ((3 * rx) ^ ry)
        if ry == 0:
            if rx:
                x, y = side - 1 - (x & (side - 1)), side - 1 - (y & (side - 1))
            x, y = y, x
        side //= 2
    return at


def make_map(path, things):
    """things: (layer, tags, [(lat, lon), ...]); more than one point makes a line."""
    tiles = {}
    for layer, tags, points in things:
        x, y, px, py = spot(*points[0])
        shape, last = number(1 << 3 | 1) + number(px << 1) + number(py << 1), (px, py)
        if len(points) > 1:
            shape += number(len(points) - 1 << 3 | 2)
            for lat, lon in points[1:]:
                nx, ny, qx, qy = spot(lat, lon)
                qx, qy = qx + 4096 * (nx - x), qy + 4096 * (ny - y)
                for d in (qx - last[0], qy - last[1]):
                    shape += number(d << 1 if d >= 0 else (-d << 1) - 1)
                last = qx, qy
        tag = b"".join(number(i) * 2 for i in range(len(tags)))
        feature = message(2, tag) + number(3 << 3) + number(1 if len(points) == 1 else 2) + message(4, shape)
        body = message(1, layer.encode()) + message(2, feature)
        body += b"".join(message(3, k.encode()) for k in tags) + b"".join(message(4, message(1, v.encode())) for v in tags.values())
        tiles.setdefault(tile_number(x, y), []).append(message(3, body + number(5 << 3) + number(4096)))
    data, entries = b"", []
    for tile in sorted(tiles):
        packed = gzip.compress(b"".join(tiles[tile]))
        entries.append((tile, len(packed), len(data)))
        data += packed
    root = number(len(entries))
    root += b"".join(number(e[0] - (entries[i - 1][0] if i else 0)) for i, e in enumerate(entries))
    root += number(1) * len(entries) + b"".join(number(e[1]) for e in entries) + b"".join(number(e[2] + 1) for e in entries)
    root = gzip.compress(root)
    head = b"PMTiles\x03" + struct.pack("<11Q", 127, len(root), 0, 0, 0, 0, 127 + len(root), len(data), 0, 0, 0)
    head += bytes([1, 2, 2, 1, 0, ZOOM]) + bytes(25)
    Path(path).write_bytes(head + root + data)


class NamesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.map, cls.index = cls.dir / "town.pmtiles", cls.dir / "town.names"
        make_map(cls.map, [
            ("places", {"name": "Gettysburg", "kind": "locality", "kind_detail": "town"}, [(39.83, -77.23)]),
            ("pois", {"name": "Gettysburg", "kind": "administrative"}, [(39.831, -77.231)]),
            ("roads", {"name": "Main Street", "kind": "major_road"}, [(39.80, -77.20), (39.81, -77.21), (39.82, -77.22)]),
            ("roads", {"name": "Main Street", "kind": "major_road"}, [(40.60, -75.40), (40.61, -75.41)]),
            ("pois", {"name": "Hershey Medical Center", "kind": "hospital"}, [(40.26, -76.67)]),
            ("pois", {"name": "St. Mary's Church", "kind": "place_of_worship"}, [(39.9, -77.0)]),
            ("water", {"name": "Écluse River", "kind": "river", "name:en": "Lock River"}, [(39.7, -77.1), (39.71, -77.12)]),
            ("water", {"name": "Écluse River", "kind": "river"}, [(39.3, -77.1), (39.31, -77.12)]),
            ("water", {"name": "Mill Creek", "kind": "stream"}, [(39.80, -77.2), (39.81, -77.21)]),
            ("water", {"name": "Mill Creek", "kind": "stream"}, [(39.95, -77.2), (39.96, -77.21)]),
            ("water", {"name": "Mill Creek", "kind": "stream"}, [(41.80, -77.2), (41.81, -77.21)]),
            ("pois", {"name": "Sacré-Cœur Næstved Þórr", "kind": "church"}, [(39.9, -77.5)]),
            ("roads", {"name": "Næstved Þórr School", "kind": "minor_road"}, [(39.9, -77.51), (39.901, -77.511)]),
            ("pois", {"name": "Næstved Þórr School", "kind": "school"}, [(39.9, -77.51)]),
            ("places", {"name": "Clear Lake", "kind": "town"}, [(39.6, -77.6)]),
            ("water", {"name": "Clear Lake", "kind": "lake"}, [(39.3, -77.6)]),
            *[("water", {"name": "Long River", "kind": "river"}, [(39.8 + n, -78.0), (39.81 + n, -78.01)]) for n in range(6)],
            ("roads", {"name": "Long River Road", "kind": "minor_road"}, [(45.0, -78.0), (45.01, -78.0)]),
            ("pois", {"kind": "bench"}, [(39.9, -77.0)]),
            ("buildings", {"name": "A Shed"}, [(39.9, -77.0)]),
        ])
        names.build(cls.map, cls.index)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def find(self, text, lat=39.83, lon=-77.23):
        return names.tidy(names.find(self.index, text, lat, lon))

    def test_a_name_is_found_where_it_is(self):
        hit = self.find("gettysburg")
        self.assertEqual([(h["name"], h["kind"]) for h in hit], [("Gettysburg", "town")])       # its boundary is not a second one
        self.assertAlmostEqual(hit[0]["lat"], 39.83, places=3)
        self.assertAlmostEqual(hit[0]["lon"], -77.23, places=3)
        self.assertAlmostEqual(self.find("main street")[0]["lat"], 39.81, places=2)             # the middle of a street

    def test_the_nearest_comes_first(self):
        self.assertEqual([round(h["lat"]) for h in self.find("main st")], [40, 41])
        self.assertEqual([round(h["lat"]) for h in self.find("main st", 40.6, -75.4)], [41, 40])

    def test_what_people_type(self):
        for text, name in (("hospital", "Hershey Medical Center"), ("st marys", "St. Mary's Church"), ("saint mary", "St. Mary's Church"),
                           ("ecluse riv", "Écluse River"), ("bakery", None), ("lock river", "Écluse River"),
                           ("medical hersh", "Hershey Medical Center"),
                           ("MAIN", "Main Street")):
            found = [h["name"] for h in self.find(text)]
            self.assertEqual(found[0] if found else None, name, text)
        self.assertEqual(len(self.find("ecluse river")), 1)                                     # a river is one thing
        self.assertEqual([round(h["lat"]) for h in self.find("mill creek")], [40, 42])          # two creeks are not
        self.assertEqual([h["kind"] for h in self.find("clear lake", 39.6, -77.6)], ["town", "lake"])
        self.assertEqual([h["name"] for h in self.find("long river")], ["Long River"] * 3 + ["Long River Road"])
        for text in ("sacre coeur", "Sacré-Cœur", "naestved thorr"):                            # as the page sends it, and as written
            self.assertIn("Sacré-Cœur Næstved Þórr", [h["name"] for h in self.find(text)], text)
        self.assertEqual({h["kind"] for h in self.find("naestved thorr school")}, {"school", "minor road"})

    def test_the_page_folds_letters_the_same_way(self):
        page = (ROOT / "maps" / "index.html").read_text()
        letters = dict(re.findall(r"'(\w)':'(\w+)'", re.search(r"var FOLD=\{(.*?)\}", page).group(1)))
        self.assertGreater(len(letters), 8)
        for letter, plain in letters.items():
            self.assertEqual(names.fold(letter), plain)

    def test_odd_searches_do_no_harm(self):
        for text in ("", " ", "a", '"', "x* OR y", "NEAR(a b)", "'; DROP TABLE names", "-", "((", "a" * 5000, "\x00\x00", "shed"):
            self.assertEqual(self.find(text), [], text[:20])
        self.assertTrue(self.find("main"))

    def test_an_index_goes_with_its_map(self):
        self.assertTrue(names.is_current(self.map, self.index))
        other = self.dir / "other.pmtiles"
        make_map(other, [("places", {"name": "Elsewhere", "kind": "town"}, [(1, 1)])])
        self.assertFalse(names.is_current(other, self.index))
        self.assertFalse(names.is_current(self.map, self.dir / "missing"))

    def test_every_tile_number_leads_back_to_its_place(self):
        for x, y in ((0, 0), (4095, 0), (0, 4095), (1177, 1553), (2048, 2047), (4095, 4095)):
            self.assertEqual(names.position(tile_number(x, y), ZOOM), (x, y))

    def test_damaged_maps_are_refused_and_leave_nothing(self):
        good = self.map.read_bytes()
        bomb = gzip.compress(bytes(names.MAX_DIRECTORY + 1))
        for data in (b"", b"nonsense" * 50, good[:100], good[:200], good[:-40], good[:140] + b"\xff" * 30 + good[170:],
                     good[:101] + b"\x1f" + good[102:], good[:-90] + b"\xff" * 90,
                     good[:16] + struct.pack("<Q", len(bomb)) + good[24:127] + bomb):
            bad, out = self.dir / "bad.pmtiles", self.dir / "bad.names"
            bad.write_bytes(data)
            run = subprocess.run([sys.executable, "-I", str(PROGRAM), str(bad), str(out)],
                                 capture_output=True, text=True, timeout=30, check=False)
            left = [out.exists(), Path(f"{out}.new").exists()]
            self.assertEqual((run.returncode, "Traceback" in run.stderr, left), (1, False, [False, False]), run.stderr)


if __name__ == "__main__":
    unittest.main()
