"""The clock part of install.sh, run with stand-ins for the tools that read and set the time."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PART = re.search(r"^# ---- the clock ----\n.*?^# ---- end of the clock ----$", (ROOT / "install.sh").read_text(), re.M | re.S).group(0)
T = 1798000000          # a time after the earliest this version accepts


class ClockTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.now(T)

    def now(self, value):
        (self.dir / "now").write_text(str(value))

    def time(self):
        return int((self.dir / "now").read_text())

    def state(self, name="state"):
        file = self.dir / name
        return file.read_text().strip() if file.exists() else None

    def run_clock(self, command, synced="no", rtc=None, settable="true"):
        if rtc is not None:
            (self.dir / "rtc").write_text(str(rtc))
        script = f"""set -euo pipefail
D={self.dir}; STATE_DIR=$D
die() {{ echo "xx $*"; exit 1; }}; log() {{ echo "== $*"; }}; history() {{ echo "$*" >> $D/history; }}; need_root() {{ :; }}
now() {{ cat $D/now; }}; get() {{ cat "$STATE_DIR/$1" 2>/dev/null || true; }}
date() {{ case "$*" in "+%s") cat $D/now ;; "-u -s @"*) echo "${{3#@}}" > $D/now ;; *) echo shown ;; esac; }}
timedatectl() {{ echo {synced}; }}; setsid() {{ :; }}
{PART}
CLOCK_STATE=$D/state; CLOCK_RTC=$D/rtc
clock_settable() {{ {settable}; }}
{command}
"""
        run = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=20, check=False)   # noqa: S607
        self.assertEqual(run.stderr, "", run)
        return run.returncode, run.stdout

    def test_a_box_that_forgot_the_time_starts_where_it_was_last_on(self):
        self.run_clock("clock_save", synced="yes")
        self.now(1000)
        self.assertEqual(self.run_clock("cmd_clock_boot", rtc=5)[0], 0)
        self.assertEqual((self.time(), self.state()), (T, "unconfirmed"))

    def test_a_first_start_is_not_before_this_version_was_made(self):
        self.now(0)
        self.run_clock("cmd_clock_boot")
        self.assertGreater(self.time(), 1797000000)

    def test_a_clock_with_a_battery_is_believed_if_it_was_right_before(self):
        self.run_clock("clock_save", synced="yes")
        self.now(T + 90000)
        self.run_clock("cmd_clock_boot", rtc=T + 90000)
        self.assertEqual((self.time(), self.state()), (T + 90000, "rtc"))
        self.assertEqual(self.run_clock(f"cmd_clock set {T + 95000}")[0], 1)

    def test_but_not_if_the_time_was_never_confirmed(self):
        self.run_clock("cmd_clock_boot; clock_save")
        self.now(T + 90000)
        self.run_clock("cmd_clock_boot", rtc=T + 90000)
        self.assertEqual(self.state(), "unconfirmed")

    def test_the_internet_settles_it(self):
        self.run_clock("cmd_clock_boot")
        self.assertEqual(self.run_clock(f"cmd_clock set {T + 10}", synced="yes")[0], 1)
        self.run_clock("clock_save", synced="yes")
        self.assertIsNone(self.state())

    def test_a_visitors_time_can_be_put_right_but_not_before_a_known_time(self):
        self.run_clock("clock_save", synced="yes")
        self.run_clock("cmd_clock_boot")
        self.assertEqual(self.run_clock(f"cmd_clock set {T + 10**8}")[0], 0)          # someone's wrong device
        self.assertEqual((self.time(), self.state()), (T + 10**8, "device"))
        self.now(T + 10**8 + 5)
        self.run_clock("clock_save; cmd_clock_boot")                                       # even after a restart
        self.assertEqual(self.run_clock(f"cmd_clock set {T + 600}")[0], 0)            # the next one is right
        self.assertEqual(self.time(), T + 600)
        code, said = self.run_clock(f"cmd_clock set {T - 5}")
        self.assertEqual((code, "earlier than" in said, self.time()), (1, True, T + 600))

    def test_odd_times_are_refused(self):
        self.run_clock("cmd_clock_boot")
        for bad in ("", "abc", "12", "9999999999", "1798000001x", "'1798000001; id'", "-1798000001", "1798000001 2"):
            self.assertEqual(self.run_clock(f"cmd_clock set {bad}")[0], 1, bad)
        self.assertEqual(self.time(), T)

    def test_a_container_leaves_the_clock_to_its_host(self):
        self.now(1000)
        self.run_clock("cmd_clock_boot; cmd_clock_keep", settable="false")
        self.assertEqual((self.time(), self.state()), (1000, None))
        self.assertEqual(self.run_clock(f"cmd_clock set {T}", settable="false")[0], 1)
        self.assertIn("the machine this runs on", self.run_clock("cmd_clock")[1])


if __name__ == "__main__":
    unittest.main()
