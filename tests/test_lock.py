"""The lock that lets one install or update run at a time (part of install.sh)."""
import fcntl
import re
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent.parent / "install.sh").read_text()
PARTS = "\n".join(re.search(rf"^{name}\(\) *{{.*?(?:^}}|}})$", SOURCE, re.M | re.S).group(0)
                  for name in ("lock_held", "lock_owner", "lock_what", "lock_busy_message", "acquire_lock"))


class LockTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.lock = Path(tmp.name) / "lock"
        self.lock.touch()
        self.start = f"set -euo pipefail\nLOCK_FILE={self.lock}\nLOCK_INFO={self.lock}.info\ndie() {{ echo \"$*\"; exit 1; }}\n{PARTS}\n"

    def bash(self, script):
        return subprocess.run(["/bin/bash", "-c", self.start + script], capture_output=True, text=True, timeout=60)

    def test_being_looked_at_is_not_being_held(self):
        looking = subprocess.Popen(["/bin/bash", "-c", self.start + "while :; do lock_held || true; done"])
        try:
            time.sleep(0.2)
            done = self.bash("for i in {1..10}; do ( acquire_lock update ); done; echo all")
        finally:
            looking.kill()
            looking.wait(timeout=10)
        self.assertEqual((done.returncode, done.stdout), (0, "all\n"), done.stderr)

    def test_somebody_who_never_stops_looking_does_not_keep_it_waiting_for_ever(self):
        self.assertIn("tries > 250", self.start)
        self.start = self.start.replace("tries > 250", "tries > 5")
        with self.lock.open() as looking:
            fcntl.flock(looking, fcntl.LOCK_SH)
            done = self.bash("acquire_lock install")
        self.assertEqual(done.returncode, 1)
        self.assertIn("Restart the box and try again", done.stdout)

    def test_a_lock_that_is_held_is_refused_at_once(self):
        holder = subprocess.Popen(["/bin/bash", "-c", self.start + "acquire_lock update; echo held; read -r _"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline(), "held\n")
            began = time.monotonic()
            done = self.bash("acquire_lock install")
            self.assertLess(time.monotonic() - began, 5)
            self.assertEqual(done.returncode, 1)
            self.assertIn(f"A faredge update is already running (PID {holder.pid})", done.stdout)
        finally:
            holder.communicate("\n", timeout=10)
        self.assertEqual(self.bash("acquire_lock install; echo mine").stdout, "mine\n")      # and is free again after it


if __name__ == "__main__":
    unittest.main()
