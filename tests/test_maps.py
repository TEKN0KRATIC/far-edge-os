"""Unit tests for the console's map areas (admin/admin.py). Standard library only."""
import importlib.util
import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "admin"))      # admin.py brings in health.py from its own folder


class FakeBuilds(BaseHTTPRequestHandler):
    """Stands in for Protomaps' list of daily world maps."""
    body = json.dumps([{"key": "20261201.pmtiles"}, {"key": "20261220.pmtiles"}])
    seen = []

    def do_GET(self):
        FakeBuilds.seen.append(self.path)
        data = self.body.encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class MapsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls.tmp.name)
        for name in ("state", "zim", "zim/maps"):
            (tmp / name).mkdir()
        (tmp / "zim" / "maps" / "world.pmtiles").write_bytes(b"x" * 300)
        (tmp / "zim" / "maps" / "town.downloading.pmtiles").write_bytes(b"x" * 40)
        (tmp / "state" / "maps-list").write_text("world -180,-85,180,85 6\ntown -105.3,39.9,-105.1,40.1 15\n"
                                                 "../etc -1,1,2,3 5\nbad 10,10,5,5 5\nhuge -1,-1,1,1 99\n")
        cls.calls = tmp / "calls"
        fake = tmp / "fake-faredge"
        fake.write_text(f'#!/bin/sh\necho "$*" >> "{cls.calls}"\nprintf \'\\033[1;32m==>\\033[0m did %s\\n\' "$*"\n')
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        # The map tool's dry run prints the size it counted; this stand-in records what it was asked.
        cls.tool_calls = tmp / "tool-calls"
        tool = tmp / "pmtiles"
        said = "2026/12/20 12:00:00 extract.go:612: Extract transferred 82 MB (overfetch 0.05) for an archive size of 78 MB"
        cls.tool_says = tmp / "tool-says"          # a test can change what the tool prints
        tool.write_text(f'#!/bin/sh\necho "$*" >> "{cls.tool_calls}"\n'
                        f'if [ -f "{cls.tool_says}" ]; then cat "{cls.tool_says}" >&2; else echo "{said}" >&2; fi\n')
        tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
        cls.builds = ThreadingHTTPServer(("127.0.0.1", 0), FakeBuilds)
        threading.Thread(target=cls.builds.serve_forever, daemon=True).start()
        os.environ.update({
            "FAREDGE_STATE_DIR": str(tmp / "state"), "FAREDGE_HISTORY": str(tmp / "history.log"),
            "ZIM_DIR": str(tmp / "zim"), "FAREDGE_CMD": str(fake), "FAREDGE_LOCK_FILE": str(tmp / "faredge.flock"),
            "FAREDGE_MAPS_TOOL": str(tool), "FAREDGE_MAPS_BUILDS": f"http://127.0.0.1:{cls.builds.server_address[1]}/builds.json",
            "FAREDGE_MAPS_SOURCE": "https://maps.example",
        })
        spec = importlib.util.spec_from_file_location("admin_maps", ROOT / "admin" / "admin.py")
        cls.admin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.admin)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), cls.admin.Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.state = tmp / "state"

    @classmethod
    def tearDownClass(cls):
        for server in (cls.server, cls.builds):
            server.shutdown()
            server.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        self.admin.ACTIONS_TAKEN.clear()
        self.admin.ESTIMATES_TAKEN.clear()
        self.admin.MAP_SOURCE.update(url="", when=0.0)
        FakeBuilds.seen = []
        for f in (self.calls, self.tool_calls, self.tool_says):
            if f.exists():
                f.unlink()

    def post(self, path, body):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method="POST", headers={"X-Requested-With": "faredge"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:   # noqa: S310
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read())

    def status(self):
        with urllib.request.urlopen(self.base + "/api/status", timeout=30) as r:   # noqa: S310
            return json.loads(r.read())

    def ran(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def test_areas_are_listed_with_what_is_stored_and_odd_lines_are_left_out(self):
        maps = self.status()["maps"]
        self.assertEqual([(a["name"], a["stored"], a["zoom"]) for a in maps], [("world", True, 6), ("town", False, 15)])
        self.assertEqual((maps[0]["size"], maps[0]["box"]), (300, [-180.0, -85.0, 180.0, 85.0]))

    def test_a_map_download_shows_its_progress_from_the_file_still_downloading(self):
        queue = self.state / "queue"
        queue.write_text("maps/town\tdownloading\tmaps/town.pmtiles\t100\t\n")
        self.addCleanup(queue.unlink)
        row = [r for r in self.status()["queue"] if r["entry"] == "maps/town"][0]
        self.assertEqual((row["have"], row["total"]), (40, 100))

    def test_saving_an_area_runs_the_command_with_checked_values(self):
        code, body = self.post("/api/maps/add", {"name": "home-town", "box": [-105.3, 39.9, -105.1, 40.1], "zoom": 15})
        self.assertEqual((code, body["ok"]), (200, True))
        self.assertEqual(self.ran(), ["maps add home-town -105.3000,39.9000,-105.1000,40.1000 15"])
        self.assertEqual(self.post("/api/maps/remove", {"name": "home-town"})[0], 200)
        self.assertEqual(self.ran()[-1], "maps remove home-town")
        self.assertEqual(self.post("/api/maps/refresh", {"name": "home-town"})[0], 200)
        self.assertEqual(self.ran()[-1], "maps refresh home-town")
        for body in ({}, {"name": "../x"}, {"name": ["a"]}):
            self.assertEqual(self.post("/api/maps/refresh", body)[0], 400, body)

    def test_a_map_has_a_date_and_says_when_a_newer_one_is_waited_for(self):
        world, town = self.status()["maps"]
        self.assertLess(abs(time.time() - world["date"]), 3600)
        self.assertEqual((world["refreshing"], town["date"], town["refreshing"]), (False, 0, False))
        marker = Path(self.tmp.name) / "zim" / "maps" / "world.refresh"
        marker.touch()
        self.addCleanup(marker.unlink)
        queue = Path(self.tmp.name) / "state" / "queue"
        queue.write_text("maps/world\tdownloading\tmaps/world.pmtiles\t900\t\n")
        self.addCleanup(queue.unlink)
        status = self.status()
        self.assertTrue(status["maps"][0]["refreshing"])
        self.assertEqual([r["have"] for r in status["queue"] if r["entry"] == "maps/world"], [0])    # not the old map's 300

    def test_areas_that_are_not_plain_are_refused_before_anything_runs(self):
        bad = [
            {"name": "../etc", "box": [0, 0, 1, 1], "zoom": 5}, {"name": "Home", "box": [0, 0, 1, 1], "zoom": 5},
            {"name": "a b", "box": [0, 0, 1, 1], "zoom": 5}, {"name": "-x", "box": [0, 0, 1, 1], "zoom": 5},
            {"name": "x" * 41, "box": [0, 0, 1, 1], "zoom": 5}, {"name": "ok", "box": [1, 0, 0, 1], "zoom": 5},
            {"name": "ok", "box": [0, 0, 1, 90], "zoom": 5}, {"name": "ok", "box": [-181, 0, 1, 1], "zoom": 5},
            {"name": "ok", "box": [0, 0, 1], "zoom": 5}, {"name": "ok", "box": ["0", 0, 1, 1], "zoom": 5},
            {"name": "ok", "box": [True, 0, 1, 1], "zoom": 5}, {"name": "ok", "box": [0, 0, 1, 1], "zoom": 16},
            {"name": "ok", "box": [0, 0, 1, 1], "zoom": "5"}, {"name": "ok", "box": [0, 0, 1, 1], "zoom": True},
            {"name": "ok", "box": "0,0,1,1", "zoom": 5}, {"name": "ok", "box": [float("nan"), 0, 1, 1], "zoom": 5},
        ]
        for body in bad:
            self.assertEqual(self.post("/api/maps/add", json.dumps(body, allow_nan=True).encode())[0], 400, body)
        for body in ({"name": "../x"}, {"name": 5}, {}, [1]):
            self.assertEqual(self.post("/api/maps/remove", body)[0], 400, body)
        self.assertEqual(self.ran(), [])

    def test_an_estimate_asks_the_map_tool_without_downloading(self):
        with unittest.mock.patch.object(self.admin.shutil, "disk_usage", return_value=self.admin.shutil._ntuple_diskusage(0, 0, 10**12)):
            code, body = self.post("/api/maps/estimate", {"box": [-105.3, 39.5, -104.6, 40.0], "zoom": 15})
        self.assertEqual((code, body["size"]), (200, 78_000_000))
        self.assertTrue(body["fits"])
        call = self.tool_calls.read_text().strip()
        self.assertEqual(call, "extract https://maps.example/20261220.pmtiles /dev/null --bbox=-105.3000,39.5000,-104.6000,40.0000 "
                               "--maxzoom=15 --dry-run")
        self.assertEqual(self.ran(), [])                                    # nothing ran as root
        self.post("/api/maps/estimate", {"box": [0, 0, 1, 1], "zoom": 10})
        self.assertEqual(len(FakeBuilds.seen), 1)                           # the newest world map is looked up once

    def estimate_says(self, text, free=10**12):
        self.tool_says.write_text(text + "\n")
        with unittest.mock.patch.object(self.admin.shutil, "disk_usage", return_value=self.admin.shutil._ntuple_diskusage(0, 0, free)):
            return self.post("/api/maps/estimate", {"box": [0, 0, 1, 1], "zoom": 10})

    def test_small_areas_are_sized_in_kilobytes(self):
        self.assertEqual(self.estimate_says("Extract transferred 1 kB for an archive size of 812 kB")[1]["size"], 812_000)
        self.assertEqual(self.estimate_says("... for an archive size of 1.5 GB")[1]["size"], 1_500_000_000)

    def test_a_size_the_tool_does_not_give_is_reported_not_guessed(self):
        for said in ("archive size of 1.2.3 MB", "archive size of lots", "nothing"):
            self.assertEqual(self.estimate_says(said)[0], 502, said)

    def test_an_area_only_fits_with_room_for_a_working_copy(self):
        self.assertFalse(self.estimate_says("archive size of 400 MB", free=900_000_000)[1]["fits"])
        self.assertTrue(self.estimate_says("archive size of 300 MB", free=900_000_000)[1]["fits"])

    def test_huge_numbers_are_refused_not_crashed_on(self):
        for box in ([10**400, 0, 1, 1], [0, 0, 1e308, 1]):
            body = b'{"box": [' + ", ".join(str(x) for x in box).encode() + b'], "zoom": 5}'
            self.assertEqual(self.post("/api/maps/estimate", body)[0], 400, box)

    def test_a_missing_map_tool_is_said_plainly(self):
        with unittest.mock.patch.object(self.admin, "MAPS_TOOL", "/nonexistent/pmtiles"):
            code, body = self.post("/api/maps/estimate", {"box": [0, 0, 1, 1], "zoom": 10})
        self.assertEqual(code, 503)
        self.assertIn("not installed", body["message"])

    def test_sizing_areas_cannot_use_up_the_buttons(self):
        self.admin.ESTIMATES_TAKEN[:] = [self.admin.time.monotonic()] * self.admin.ESTIMATES_PER_MINUTE
        self.assertEqual(self.post("/api/maps/estimate", {"box": [0, 0, 1, 1], "zoom": 10})[0], 429)
        self.assertEqual(self.post("/api/pause", b"")[0], 200)                # Pause still works

    def test_saving_an_area_can_start_a_maps_only_download(self):
        self.assertEqual(self.post("/api/maps/update", b"")[0], 200)
        self.assertEqual(self.ran(), ["update maps"])

    def test_the_newest_build_is_chosen_by_name_not_position(self):
        FakeBuilds.body, good = json.dumps([{"key": "20261220.pmtiles"}, {"key": "20261101.pmtiles"}]), FakeBuilds.body
        self.addCleanup(setattr, FakeBuilds, "body", good)
        self.post("/api/maps/estimate", {"box": [0, 0, 1, 1], "zoom": 10})
        self.assertIn("20261220.pmtiles", self.tool_calls.read_text())

    def test_an_unreadable_build_list_is_reported_not_guessed(self):
        FakeBuilds.body, good = json.dumps([{"key": "../../etc/passwd"}]), FakeBuilds.body
        self.addCleanup(setattr, FakeBuilds, "body", good)
        self.assertEqual(self.post("/api/maps/estimate", {"box": [0, 0, 1, 1], "zoom": 10})[0], 502)
        self.assertFalse(self.tool_calls.exists())


if __name__ == "__main__":
    unittest.main()
