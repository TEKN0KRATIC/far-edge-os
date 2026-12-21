"""Tests for the map search's place list builder (admin/places.py). Standard library only."""
import functools
import importlib.util
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("places", ROOT / "admin" / "places.py")
places = importlib.util.module_from_spec(spec)
spec.loader.exec_module(places)


def city(gid, name, plain, lat, lon, cc, a1, people, kind="PPL"):
    """One line of GeoNames' cities file (19 tab-separated fields)."""
    fields = [str(gid), name, plain, "", str(lat), str(lon), "P", kind, cc, "", a1, "", "", "", str(people), "", "", "", ""]
    return "\t".join(fields) + "\n"


class PlacesTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        d = Path(self.dir.name)
        lines = [city(1, "Boulder", "Boulder", 40.015, -105.2706, "US", "CO", 108000),
                 city(2, "Zürich", "Zuerich", 47.3667, 8.55, "CH", "ZH", 341000),
                 city(3, "Denver", "Denver", 39.7392, -104.9847, "US", "CO", 715000),
                 "a line that is not a city\n",
                 city(4, "Nowhere", "Nowhere", 95, 0, "US", "CO", 1),            # not a place on Earth
                 city(5, "Somewhere", "Somewhere", "x", 0, "US", "CO", 1),
                 city(6, "Zürich (Kreis 11)", "Zuerich (Kreis 11)", 47.42, 8.54, "CH", "ZH", 70000, kind="PPLX"),
                 city(7, "Kowloon", "Kowloon", 22.3167, 114.1833, "HK", "", 2232339, kind="PPLX")]
        # Enough places to be the real file's kind; the three above are the ones looked at.
        lines += [city(100 + i, f"Town {i}", f"Town {i}", 10, 10, "US", "CO", 15000) for i in range(1000)]
        with zipfile.ZipFile(d / "cities15000.zip", "w") as z:
            z.writestr("cities15000.txt", "".join(lines))
        (d / "admin1CodesASCII.txt").write_text("US.CO\tColorado\tColorado\t5417618\nCH.ZH\tZurich\tZurich\t2657895\n")
        (d / "countryInfo.txt").write_text("# a comment\nUS\tUSA\t840\tUS\tUnited States\tWashington\n"
                                           "CH\tCHE\t756\tSZ\tSwitzerland\tBern\n")
        self.folder = d

    def build(self):
        return places.build(self.folder, min_regions=1, min_countries=1)     # the fixture has two of each

    def test_largest_places_first_with_region_and_country(self):
        data = self.build()
        self.assertEqual(data["places"][1:4], [["Denver", "", 39.7392, -104.9847, "Colorado", "United States"],
                                              ["Zürich", "Zuerich", 47.3667, 8.55, "Zurich", "Switzerland"],
                                              ["Boulder", "", 40.015, -105.2706, "Colorado", "United States"]])
        self.assertIn("CC BY 4.0", data["licence"])

    def test_lines_that_are_not_places_are_skipped(self):
        names = {p[0] for p in self.build()["places"]}
        self.assertFalse(names & {"Nowhere", "Somewhere"})
        self.assertNotIn("Zürich (Kreis 11)", names)                       # a part named after its city is left out
        self.assertIn("Kowloon", names)                                     # a part with its own name stays

    def test_a_file_that_is_not_the_expected_one_is_refused(self):
        with zipfile.ZipFile(self.folder / "cities15000.zip", "w") as z:
            z.writestr("cities15000.txt", city(1, "Only", "Only", 1, 1, "US", "CO", 1))
        with self.assertRaises(ValueError):
            self.build()

    def test_region_and_country_files_that_are_nearly_empty_are_refused(self):
        (self.folder / "countryInfo.txt").write_text("<html>Sign in to this Wi-Fi</html>\n")
        with self.assertRaises(ValueError):
            places.build(self.folder)                                       # the real minimums

    def run_main(self, out):
        """main() as the installer runs it, with the fixture's two regions and countries allowed."""
        argv = sys.argv
        sys.argv = ["places.py", str(self.folder), str(out)]
        try:
            with unittest.mock.patch.object(places, "build", functools.partial(places.build, min_regions=1, min_countries=1)):
                places.main()
        finally:
            sys.argv = argv

    def test_the_list_is_written_for_the_page(self):
        out = self.folder / "places.json"
        self.run_main(out)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["places"][1][0], "Denver")
        self.assertEqual(oct(out.stat().st_mode & 0o777), "0o644")
        self.assertFalse((self.folder / "places.json.new").exists())

    def test_a_bad_download_keeps_the_old_list(self):
        out = self.folder / "places.json"
        out.write_text('{"old": true}')
        with zipfile.ZipFile(self.folder / "cities15000.zip", "w") as z:
            z.writestr("other.txt", "")
        with self.assertRaises(KeyError):
            self.run_main(out)
        self.assertEqual(out.read_text(), '{"old": true}')

    def test_a_write_cut_short_keeps_the_old_list_and_leaves_nothing(self):
        out = self.folder / "places.json"
        out.write_text('{"old": true}')
        with unittest.mock.patch.object(places.os, "replace", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(OSError):
                self.run_main(out)
        self.assertEqual(out.read_text(), '{"old": true}')                 # byte for byte
        self.assertEqual(sorted(os.listdir(self.folder)), ["admin1CodesASCII.txt", "cities15000.zip", "countryInfo.txt", "places.json"])


if __name__ == "__main__":
    unittest.main()
