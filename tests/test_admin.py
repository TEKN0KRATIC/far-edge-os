"""Unit tests for the update page server (admin/admin.py). Standard library only."""
import fcntl
import importlib.util
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import test_names  # noqa: E402  (its small map)

sys.path.insert(0, str(ROOT / "admin"))      # admin.py brings in health.py from its own folder
# Removing a collection deletes files; like everything else, it needs no password.
REMOVE = "/api/content/remove"
REMOVE_BODY = b'{"entry": "wikipedia/old"}'


def load_admin(env):
    os.environ.update(env)
    spec = importlib.util.spec_from_file_location("admin", ROOT / "admin" / "admin.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AdminServerTest(unittest.TestCase):
    def test_the_clock_is_only_doubted_when_the_box_says_so(self):
        folder = Path(self.tmp.name)
        note, tool = folder / "clock-state", folder / "timedatectl"
        self.addCleanup(note.unlink, missing_ok=True)
        with mock.patch.object(self.admin, "CLOCK_STATE", str(note)), mock.patch.object(self.admin, "TIMEDATECTL", str(tool)), \
                mock.patch.object(self.admin, "CLOCK_NTP", str(folder / "no-such-file")):
            for said, synced, sure in ((None, "no", True), ("rtc", "no", True), ("unconfirmed", "no", False), ("unconfirmed", "yes", True),
                                       ("device", "no", False), ("unconfirmed", None, False)):
                self.admin.SYNCED["checked"] = None
                note.unlink(missing_ok=True)
                tool.unlink(missing_ok=True)
                if said:
                    note.write_text(said + "\n")
                if synced:
                    tool.write_text(f"#!/bin/sh\necho {synced}\n")
                    tool.chmod(0o755)
                self.assertEqual(self.admin.clock_sure(), sure, (said, synced))

    def test_a_visitors_time_is_checked_before_anything_runs(self):
        for bad in ({}, {"epoch": "1798000000"}, {"epoch": 1798000000.5}, {"epoch": True}, {"epoch": -1}, {"epoch": 10**10}):
            self.assertEqual(self.request("/api/clock", "POST", body=json.dumps(bad).encode())[0], 400, bad)
        self.assertNotIn("clock", self.calls_made())
        self.assertEqual(self.request("/api/clock", "POST", body=b'{"epoch": 1798000000}')[0], 200)
        self.assertEqual(self.calls_made()[-1], "clock")

    def test_a_drive_goes_by_its_id_and_plain_names(self):
        good = {"drive": "0123456789ab", "names": ["wikipedia/knots_en", "knots_en", "maps/town"]}
        for bad in ({}, {"drive": "/dev/sda1"}, {"drive": "0123456789ab\n"}, {"drive": 5}, {**good, "names": "all"},
                    {**good, "names": ["-rf"]}, {**good, "names": ["../x"]}, {**good, "names": ["a b"]},
                    {**good, "names": [1]}, {**good, "names": ["a"] * 501}):
            self.assertEqual(self.request("/api/drive/import", "POST", body=json.dumps(bad).encode())[0], 400, bad)
        self.assertEqual(self.request("/api/drive/format", "POST", body=json.dumps(good).encode())[0], 404)
        self.assertFalse([c for c in self.calls_made() if c.startswith("drive")])
        for action in ("import", "export"):
            self.assertEqual(self.request("/api/drive/" + action, "POST", body=json.dumps(good).encode())[0], 200)
            self.assertEqual(self.calls_made()[-1], "drive")
        self.assertEqual(self.request("/api/drive/look", "POST")[0], 200)

    def test_what_the_page_shows_about_drives(self):
        lock, copying = Path(self.tmp.name) / "drive-lock", Path(self.tmp.name) / "copying"
        copying.write_bytes(b"x" * 40)
        for name in ("drives", "drive-job", "drive-now"):
            self.addCleanup((self.state / name).unlink, missing_ok=True)
        with mock.patch.object(self.admin, "DRIVE_LOCK", str(lock)):
            self.assertEqual(self.admin.drives(), {"looked": 0, "given": True, "drives": [], "job": None})
            for text in ("not json", "[]", "5", '{"looked": "x"}'):
                (self.state / "drives").write_text(text)
                self.assertEqual(self.admin.drives()["drives"], [], text)
            now = int(self.admin.time.time())
            (self.state / "drives").write_text(json.dumps({"looked": now, "given": False, "drives": [{"id": "a"}]}))
            self.assertEqual(self.admin.drives(), {"looked": now, "given": False, "drives": [{"id": "a"}], "job": None})
            (self.state / "drives").write_text(json.dumps({"looked": now - 3600, "drives": [{"id": "a"}]}))
            self.assertEqual(self.admin.drives()["drives"], [])               # another drive may be in by now
            (self.state / "drive-job").write_text("running\nexport\n0123456789ab\nSTICK\n\n")
            (self.state / "drive-now").write_text(f"zim/knots.zim\n100\n{copying}\n")
            with open(lock, "w") as f:
                fcntl.flock(f, fcntl.LOCK_EX)
                job = self.admin.drives()["job"]
                self.assertEqual((job["state"], job["label"], job["file"], job["have"], job["total"]),
                                 ("running", "STICK", "zim/knots.zim", 40, 100))
                copying.unlink()
                self.assertIsNone(self.admin.drives()["job"]["have"])
            for state in ("running", "starting"):                              # nobody holds the lock: the power went
                (self.state / "drive-job").write_text(state + "\nexport\n0123456789ab\nSTICK\n\n")
                job = self.admin.drives()["job"]
                self.assertEqual(job["state"], "failed")
                self.assertIn("cut off", job["said"])

    def test_names_in_the_saved_maps(self):
        maps, kept = Path(self.tmp.name) / "zim" / "maps", Path(self.tmp.name) / "names"
        maps.mkdir()
        kept.mkdir()
        self.addCleanup(shutil.rmtree, maps)
        self.addCleanup(shutil.rmtree, kept)
        self.addCleanup((self.state / "maps-list").unlink)
        (self.state / "maps-list").write_text("town -78,39,-75,41 12\nbroken 1,1,2,2 12\n")
        test_names.make_map(maps / "town.pmtiles", [("places", {"name": "Gettysburg", "kind": "town"}, [(39.83, -77.23)])])
        (maps / "broken.pmtiles").write_bytes(b"not a map")
        (kept / "gone.names").touch()
        with mock.patch.object(self.admin, "NAMES_DIR", str(kept)):
            before = json.loads(self.request("/api/names?q=getty&lat=39&lon=-77")[1])
            self.assertEqual((before["results"], sorted(before["waiting"])), ([], ["broken", "town"]))
            self.admin.index_maps()
            self.assertEqual([f.name for f in kept.iterdir()], ["town.names"])
            found = json.loads(self.request("/api/names?q=getty&lat=39&lon=-77")[1])
            self.assertEqual([r["name"] for r in found["results"]], ["Gettysburg"])
            with mock.patch.object(self.admin.subprocess, "run") as run:       # nothing is read twice, not even the broken one
                self.admin.index_maps()
                self.assertFalse(run.called)
                self.assertEqual(json.loads(self.request("/api/names?q=getty")[1])["waiting"], [])       # and nobody is told to wait
                self.admin.UNREADABLE["broken"] = (self.admin.UNREADABLE["broken"][0], -4000)             # an hour later
                run.side_effect = self.admin.subprocess.TimeoutExpired("names.py", 1)
                (kept / "town.names").unlink()
                self.admin.index_maps()
                self.assertEqual(run.call_count, 2)     # one too slow does not stop the next
                self.admin.index_maps()
                self.assertEqual(run.call_count, 2)                                                      # nor is it tried again at once
                self.admin.UNREADABLE.clear()
                (kept / "town.names.new").touch()
                run.side_effect = None
                run.return_value = mock.Mock(returncode=-9, stderr="")                     # killed, for want of memory
                self.admin.index_maps()
                self.admin.index_maps()
                self.assertEqual((run.call_count, list(kept.iterdir())), (4, []))
                self.assertLess(self.admin.time.monotonic() - self.admin.UNREADABLE["broken"][1], 60)
            for bad in ("lat=x", "lat=99", "lon=nan", "lon=999", "lat=inf"):
                self.assertEqual(self.request("/api/names?q=getty&" + bad)[0], 400, bad)

    def test_the_machines_health_is_served(self):
        with urllib.request.urlopen(self.base + "/api/health", timeout=10) as r:   # noqa: S310
            lines = json.load(r)["lines"]
        self.assertTrue(lines)
        self.assertEqual({tuple(sorted(x)) for x in lines}, {("advice", "id", "label", "level", "text")})

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls.tmp.name)
        (tmp / "state").mkdir()
        (tmp / "zim").mkdir()
        (tmp / "zim" / "a_2026-01.zim").write_bytes(b"x" * 2048)
        (tmp / "zim" / "b_2026-02.zim").write_bytes(b"x" * 100)
        (tmp / "zim" / "b_2026-02.zim.part").touch()
        (tmp / "zim" / "notes.txt").write_text("ignored")
        (tmp / "history.log").write_text("2026-01-01 00:00:00  update started\n2026-01-01 00:01:00  update finished\n")
        # A stand-in for `sudo faredge`: records the action, fails for "pause".
        cls.calls = tmp / "calls"
        fake = tmp / "fake-faredge"
        # It prints the same colour codes the real command does.
        fake.write_text(
            "#!/bin/sh\n"
            f'echo "$1" >> "{cls.calls}"\n'
            'if [ "$1" = pause ]; then printf \'\\033[1;31mxx\\033[0m  No update is running.\\n\' >&2; exit 1; fi\n'
            'printf \'\\033[1;32m==>\\033[0m ok %s\\n\' "$1"\n'
        )
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        cls.admin = load_admin({
            "FAREDGE_STATE_DIR": str(tmp / "state"), "FAREDGE_HISTORY": str(tmp / "history.log"),
            "ZIM_DIR": str(tmp / "zim"), "FAREDGE_CMD": str(fake),
            "FAREDGE_LOCK_FILE": str(tmp / "faredge.flock"),
            "CONTENT": "sample", "HOTSPOT": "0", "TLS": "internal", "UPSTREAM": "https://upstream.example",
        })
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), cls.admin.Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.state = tmp / "state"
        cls.tmp_path = tmp

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def request(self, path, method="GET", header=True, body=None):
        if body is None:
            body = REMOVE_BODY if path == REMOVE else b""
        req = urllib.request.Request(self.base + path, method=method, data=body if method == "POST" else None)
        if header and method == "POST":
            req.add_header("X-Requested-With", "faredge")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read().decode(), resp.headers
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode(), err.headers

    def calls_made(self):
        return self.calls.read_text().split() if self.calls.exists() else []

    def test_status_reports_the_version_from_the_version_file(self):
        expected = (ROOT / "VERSION").read_text().split()[0]
        self.assertRegex(expected, r"^\d+\.\d+\.\d+$")
        self.assertEqual(json.loads(self.request("/api/status")[1])["version"], expected)

    def test_status_reports_how_the_box_is_set_up(self):
        status = json.loads(self.request("/api/status")[1])
        self.assertEqual((status["content"], status["hotspot"], status["tls"], status["upstream"]),
                         ("sample", "0", "internal", "https://upstream.example"))

    def test_server_listens_only_on_this_machine_by_default(self):
        source = (ROOT / "admin" / "admin.py").read_text()
        self.assertIn('os.environ.get("ADMIN_LISTEN", "127.0.0.1:8082")', source)
        self.assertNotIn("0.0.0.0", source)

    def test_page_is_served_from_the_html_file(self):
        code, body, headers = self.request("/")
        self.assertEqual(code, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertEqual(body, (ROOT / "admin" / "index.html").read_text())
        self.assertEqual(headers["X-Frame-Options"], "DENY")

    def test_status_lists_only_zim_files_and_flags_incomplete_ones(self):
        code, body, _ = self.request("/api/status")
        data = json.loads(body)
        self.assertEqual(code, 200)
        self.assertEqual([f["name"] for f in data["files"]], ["a_2026-01.zim", "b_2026-02.zim"])
        self.assertEqual([f["incomplete"] for f in data["files"]], [False, True])
        self.assertEqual(data["files"][0]["size"], 2048)
        self.assertEqual(data["history"][0], "2026-01-01 00:01:00  update finished")   # newest first
        self.assertEqual(data["state"], "never updated")

    def hold_lock(self, what="update", note=True):
        """Hold the kernel lock the way a running script does, and release it when the test ends."""
        path = self.tmp_path / "faredge.flock"
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.addCleanup(os.close, fd)
        info = Path(str(path) + ".info")
        if note:
            info.write_text(f"4242 {what}\n")
            self.addCleanup(info.unlink)

    def status_with_state(self, state):
        (self.state / "state").write_text(state + "\n")
        self.addCleanup((self.state / "state").unlink)
        return json.loads(self.request("/api/status")[1])

    def test_running_state_with_nothing_holding_the_lock_is_interrupted(self):
        data = self.status_with_state("running")
        self.assertEqual((data["state"], data["running"]), ("interrupted", False))

    def test_a_note_left_by_a_dead_run_is_ignored(self):
        # The lock file and its note exist, as after a crash, but nothing holds the lock.
        path = self.tmp_path / "faredge.flock"
        path.touch()
        info = Path(str(path) + ".info")
        info.write_text("4242 update\n")
        self.addCleanup(info.unlink)
        data = self.status_with_state("running")
        self.assertEqual((data["state"], data["running"]), ("interrupted", False))

    def test_a_foreground_install_is_running_but_not_pausable(self):
        self.hold_lock("install")
        data = self.status_with_state("running")
        self.assertEqual((data["state"], data["running"]), ("running", False))

    def test_a_held_lock_without_its_note_yet_counts_as_an_update(self):
        self.hold_lock(note=False)
        data = self.status_with_state("running")
        self.assertEqual((data["state"], data["running"]), ("running", True))

    def test_checking_the_lock_does_not_take_it(self):
        self.hold_lock()
        for _ in range(3):
            self.assertTrue(self.status_with_state_noclean("running")["running"])
        # A second exclusive attempt must still fail: the checks left the holder's lock intact.
        fd = os.open(self.tmp_path / "faredge.flock", os.O_RDWR)
        self.addCleanup(os.close, fd)
        with self.assertRaises(OSError):
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def status_with_state_noclean(self, state):
        (self.state / "state").write_text(state + "\n")
        data = json.loads(self.request("/api/status")[1])
        (self.state / "state").unlink()
        return data

    def test_progress_fields_for_the_current_download(self):
        (self.state / "current").write_text("a_2026-01.zim\n")
        (self.state / "total").write_text("4096\n")
        try:
            data = json.loads(self.request("/api/status")[1])
            self.assertEqual((data["current"], data["have"], data["total"]), ("a_2026-01.zim", 2048, 4096))
        finally:
            (self.state / "current").unlink()
            (self.state / "total").unlink()

    def setUp(self):
        self.admin.ACTIONS_TAKEN.clear()           # each test starts with a clean slate

    def test_no_action_needs_a_password(self):
        self.admin.ACTIONS_TAKEN.clear()
        for path, called in (("/api/update", "update"), ("/api/resume", "resume"), (REMOVE, "content")):
            code, body, _ = self.request(path, "POST")
            self.assertEqual((code, json.loads(body)["ok"]), (200, True), path)
            self.assertEqual(self.calls_made()[-1], called)
        self.assertFalse(hasattr(self.admin, "password_ok"))
        self.assertFalse((ROOT / "admin" / "hash_password.py").exists())

    def test_the_box_answers_only_to_its_own_names(self):
        ok = ("127.0.0.1", "127.0.0.1:8480", "192.168.1.75", "10.42.0.1:443", "[::1]", "[fe80::1]:8444", "localhost:8480",
              "faredge", "box.lan", "MacBook-Air.local", "mybox.home.arpa", "box.lan.", "Mybox.Example.Org:443")
        refused = ("evil.example", "evil.example:8480", "box.lan.evil.example", "localhost.evil.example", "", " ",
                   "example.org", "a" * 300 + ".lan")
        self.admin.BOX_NAMES.add("mybox.example.org")                 # a name the installer was told about
        self.addCleanup(self.admin.BOX_NAMES.discard, "mybox.example.org")
        for host in ok:
            self.assertTrue(self.admin.host_ok(host), host)
        for host in refused:
            self.assertFalse(self.admin.host_ok(host), host)

    def test_a_request_under_another_name_is_refused_before_anything_happens(self):
        """DNS rebinding: a page on evil.example whose address now points at the box."""
        before = self.calls_made()
        for method, path in (("POST", "/api/update"), ("POST", REMOVE), ("GET", "/api/status"), ("GET", "/home")):
            body = REMOVE_BODY if path == REMOVE else b""
            req = urllib.request.Request(self.base + path, method=method, data=body if method == "POST" else None)
            req.add_header("Host", "evil.example")
            req.add_header("X-Requested-With", "faredge")
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(req, timeout=10)
            self.assertEqual(caught.exception.code, 421, path)
        self.assertEqual(self.calls_made(), before)

    def test_actions_are_limited_for_everyone_together(self):
        self.admin.ACTIONS_TAKEN.clear()
        limit = self.admin.ACTIONS_PER_MINUTE
        codes = [self.request("/api/update", "POST")[0] for _ in range(limit + 3)]
        self.assertEqual((codes.count(200), codes.count(429)), (limit, 3))
        self.assertEqual(self.request(REMOVE, "POST")[0], 429)                  # removing counts too
        self.admin.ACTIONS_TAKEN.clear()

    def test_actions_need_the_custom_header(self):
        before = self.calls_made()
        self.assertEqual(self.request("/api/update", "POST", header=False)[0], 403)
        self.assertEqual(self.request(REMOVE, "POST", header=False)[0], 403)
        self.assertEqual(self.calls_made(), before)

    def test_wrong_header_value_is_rejected(self):
        req = urllib.request.Request(self.base + "/api/update", method="POST", data=b"")
        req.add_header("X-Requested-With", "XMLHttpRequest")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(ctx.exception.code, 403)

    def test_a_live_updater_process_is_reported_as_running(self):
        self.hold_lock("update")
        data = self.status_with_state("running")
        self.assertEqual((data["state"], data["running"]), ("running", True))

    def test_query_strings_are_ignored(self):
        self.assertEqual(self.request("/?x=1")[0], 200)
        self.assertEqual(self.request("/api/status?t=123")[0], 200)

    def test_a_command_that_cannot_be_run_gives_a_clean_error(self):
        original = self.admin.CMD
        self.admin.CMD = ["/nonexistent/faredge"]
        try:
            code, body, _ = self.request(REMOVE, "POST")
            self.assertEqual(code, 500)
            self.assertFalse(json.loads(body)["ok"])
        finally:
            self.admin.CMD = original

    def test_unknown_actions_and_paths_are_rejected(self):
        before = self.calls_made()
        for path in ("/api/reboot", "/api/update/../../etc", "/api/", "/update", "/api/status"):
            self.assertEqual(self.request(path, "POST")[0], 404, path)
        self.assertEqual(self.request("/etc/passwd")[0], 404)
        self.assertEqual(self.calls_made(), before)

    def test_successful_action_runs_the_command_and_strips_colour_codes(self):
        code, body, _ = self.request("/api/update", "POST")
        self.assertEqual((code, json.loads(body)), (200, {"ok": True, "message": "ok update"}))
        self.assertEqual(self.calls_made()[-1], "update")

    def test_failed_action_reports_the_error(self):
        code, body, _ = self.request("/api/pause", "POST")
        self.assertEqual(code, 409)
        self.assertEqual(json.loads(body), {"ok": False, "message": "No update is running."})


if __name__ == "__main__":
    unittest.main()
