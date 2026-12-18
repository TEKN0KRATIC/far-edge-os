"""Unit tests for the update page server (admin/admin.py). Standard library only."""
import base64
import fcntl
import hashlib
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PASSWORD = "correct-horse"


def load_admin(env):
    os.environ.update(env)
    spec = importlib.util.spec_from_file_location("admin", ROOT / "admin" / "admin.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AdminServerTest(unittest.TestCase):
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
        salt = "abcd"
        (tmp / "hash").write_text(salt + "$" + hashlib.sha256((salt + PASSWORD).encode()).hexdigest() + "\n")
        # A stand-in for `sudo prepperbox`: records the action, fails for "pause".
        cls.calls = tmp / "calls"
        fake = tmp / "fake-prepperbox"
        # It prints the same colour codes the real command does.
        fake.write_text(
            "#!/bin/sh\n"
            f'echo "$1" >> "{cls.calls}"\n'
            'if [ "$1" = pause ]; then printf \'\\033[1;31mxx\\033[0m  No update is running.\\n\' >&2; exit 1; fi\n'
            'printf \'\\033[1;32m==>\\033[0m ok %s\\n\' "$1"\n'
        )
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        cls.admin = load_admin({
            "PREPPERBOX_STATE_DIR": str(tmp / "state"), "PREPPERBOX_HISTORY": str(tmp / "history.log"),
            "PREPPERBOX_ADMIN_HASH": str(tmp / "hash"), "ZIM_DIR": str(tmp / "zim"), "PREPPERBOX_CMD": str(fake),
            "PREPPERBOX_LOCK_FILE": str(tmp / "prepperbox.flock"),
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

    def request(self, path, method="GET", password=None, header=True):
        req = urllib.request.Request(self.base + path, method=method, data=b"" if method == "POST" else None)
        if password is not None:
            req.add_header("Authorization", "Basic " + base64.b64encode(f"admin:{password}".encode()).decode())
        if header and method == "POST":
            req.add_header("X-Requested-With", "prepperbox")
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
        path = self.tmp_path / "prepperbox.flock"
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
        path = self.tmp_path / "prepperbox.flock"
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
        fd = os.open(self.tmp_path / "prepperbox.flock", os.O_RDWR)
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
        self.admin.THROTTLE.failures = []          # each test starts with a clean slate

    def set_hash(self, text):
        path = self.tmp_path / "hash"
        original = path.read_text()
        path.write_text(text)
        self.addCleanup(path.write_text, original)

    def test_current_hash_format_is_accepted(self):
        salt = "00112233445566778899aabbccddeeff"
        digest = hashlib.pbkdf2_hmac("sha256", b"new-style-pass", bytes.fromhex(salt), 1000).hex()
        self.set_hash(f"pbkdf2_sha256$1000${salt}${digest}\n")
        self.assertEqual(self.request("/api/update", "POST", password="new-style-pass")[0], 200)
        self.assertEqual(self.request("/api/update", "POST", password="wrong")[0], 401)

    def test_installer_and_server_agree_on_the_hash(self):
        """Run the program the installer runs and check the server accepts its output."""
        out = subprocess.run([sys.executable, str(ROOT / "admin" / "hash_password.py")],
                             env={**os.environ, "ADMIN_PASS": "from the installer"},
                             capture_output=True, text=True, check=True).stdout
        self.assertTrue(out.startswith("pbkdf2_sha256$600000$"))
        self.assertTrue(self.admin.hash_matches(out, "from the installer"))
        self.assertFalse(self.admin.hash_matches(out, "from the installer "))

    def test_hashing_refuses_an_empty_password(self):
        env = {k: v for k, v in os.environ.items() if k != "ADMIN_PASS"}
        run = subprocess.run([sys.executable, str(ROOT / "admin" / "hash_password.py")], env=env, capture_output=True, text=True)
        self.assertNotEqual(run.returncode, 0)
        self.assertEqual(run.stdout, "")

    def test_malformed_hash_files_never_match(self):
        for bad in ("", "\n", "x", "pbkdf2_sha256$abc$00$00", "pbkdf2_sha256$1000$zz$00", "pbkdf2_sha256$0$00$00",
                    "pbkdf2_sha256$99999999999$00$00", "a$b$c", "pbkdf2_sha256$1000$00"):
            self.assertFalse(self.admin.hash_matches(bad, ""), bad)
            self.assertFalse(self.admin.hash_matches(bad, "x"), bad)

    def test_guessing_is_locked_out_for_everyone_and_a_correct_password_does_not_bypass_it(self):
        before = self.calls_made()
        for _ in range(5):
            self.assertEqual(self.request("/api/update", "POST", password="wrong")[0], 401)
        code, body, headers = self.request("/api/update", "POST", password="wrong")
        self.assertEqual(code, 429)
        self.assertGreater(int(headers["Retry-After"]), 0)
        self.assertIn("Too many wrong passwords", json.loads(body)["message"])
        # Locked out means locked out: even the right password is not checked during the window.
        self.assertEqual(self.request("/api/update", "POST", password=PASSWORD)[0], 429)
        self.assertEqual(self.calls_made(), before)
        self.assertEqual(self.request("/api/status")[0], 200)      # reading stays available

    def test_lockout_ends_after_the_window_and_success_clears_the_count(self):
        throttle = self.admin.Throttle()
        for i in range(5):
            self.assertEqual(throttle.reserve(now=100 + i), 0)
        self.assertGreater(throttle.reserve(now=110), 0)
        self.assertEqual(len(throttle.failures), 5)                     # refused attempts are not added
        self.assertEqual(throttle.reserve(now=100 + throttle.WINDOW + 1), 0)
        throttle.succeeded()
        for i in range(5):
            self.assertEqual(throttle.reserve(now=300 + i), 0)

    def test_a_burst_of_parallel_guesses_cannot_get_past_the_limit(self):
        """Every request arrives before any has been answered; only five may be checked."""
        checked, real = [], self.admin.hash_matches

        def counting(stored, password):
            checked.append(password)
            time.sleep(0.05)                                            # stand in for the slow hash
            return real(stored, password)

        self.admin.hash_matches = counting
        self.addCleanup(setattr, self.admin, "hash_matches", real)
        before, codes = self.calls_made(), []
        start = threading.Barrier(20)

        def guess(i):
            start.wait()
            # All wrong: a correct password clears the count by design, which would let later guesses in this
            # burst be checked too and make the numbers below depend on thread timing.
            codes.append(self.request("/api/update", "POST", password=f"guess-{i}")[0])

        threads = [threading.Thread(target=guess, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(checked), 5)
        self.assertEqual((codes.count(401), codes.count(429)), (5, 15))
        self.assertEqual(self.calls_made(), before)

    def test_a_damaged_hash_file_is_a_wrong_password_not_a_crash(self):
        self.set_hash("pbkdf2_sha256$1000$00$caf\u00e9\n")
        self.assertEqual(self.request("/api/update", "POST", password="x")[0], 401)
        self.set_hash("s\u00e4lt$d\u00efgest\n")
        self.assertEqual(self.request("/api/update", "POST", password="x")[0], 401)

    def test_passwords_with_colons_and_non_ascii_letters_work(self):
        for password in ("a:b:c", "p$ss:w$rd", "p\u00e4ssw\u00f6rd \u65e5\u672c"):
            out = subprocess.run([sys.executable, str(ROOT / "admin" / "hash_password.py")],
                                 env={**os.environ, "ADMIN_PASS": password}, capture_output=True, text=True, check=True).stdout
            self.set_hash(out)
            self.admin.THROTTLE.failures = []
            self.assertEqual(self.request("/api/update", "POST", password=password)[0], 200, password)

    def test_actions_need_the_password(self):
        before = self.calls_made()
        self.assertEqual(self.request("/api/update", "POST")[0], 401)
        self.assertEqual(self.request("/api/update", "POST", password="wrong")[0], 401)
        self.assertEqual(self.calls_made(), before)

    def test_actions_need_the_custom_header(self):
        before = self.calls_made()
        self.assertEqual(self.request("/api/update", "POST", password=PASSWORD, header=False)[0], 403)
        self.assertEqual(self.calls_made(), before)

    def test_malformed_credentials_are_rejected(self):
        before = self.calls_made()
        for value in ("Bearer abc", "Basic", "Basic !!!not-base64!!!", "Basic " + base64.b64encode(b"no-colon").decode(), ""):
            req = urllib.request.Request(self.base + "/api/update", method="POST", data=b"")
            req.add_header("X-Requested-With", "prepperbox")
            if value:
                req.add_header("Authorization", value)
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=10)
            self.assertEqual(ctx.exception.code, 401, value)
        self.assertEqual(self.calls_made(), before)

    def test_wrong_header_value_is_rejected(self):
        req = urllib.request.Request(self.base + "/api/update", method="POST", data=b"")
        req.add_header("X-Requested-With", "XMLHttpRequest")
        req.add_header("Authorization", "Basic " + base64.b64encode(f"admin:{PASSWORD}".encode()).decode())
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
        self.admin.CMD = ["/nonexistent/prepperbox"]
        try:
            code, body, _ = self.request("/api/update", "POST", password=PASSWORD)
            self.assertEqual(code, 500)
            self.assertFalse(json.loads(body)["ok"])
        finally:
            self.admin.CMD = original

    def test_unknown_actions_and_paths_are_rejected(self):
        before = self.calls_made()
        for path in ("/api/reboot", "/api/update/../../etc", "/api/", "/update", "/api/status"):
            self.assertEqual(self.request(path, "POST", password=PASSWORD)[0], 404, path)
        self.assertEqual(self.request("/etc/passwd")[0], 404)
        self.assertEqual(self.calls_made(), before)

    def test_successful_action_runs_the_command_and_strips_colour_codes(self):
        code, body, _ = self.request("/api/update", "POST", password=PASSWORD)
        self.assertEqual((code, json.loads(body)), (200, {"ok": True, "message": "ok update"}))
        self.assertEqual(self.calls_made()[-1], "update")

    def test_failed_action_reports_the_error(self):
        code, body, _ = self.request("/api/pause", "POST", password=PASSWORD)
        self.assertEqual(code, 409)
        self.assertEqual(json.loads(body), {"ok": False, "message": "No update is running."})


if __name__ == "__main__":
    unittest.main()
