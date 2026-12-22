"""The machine's health lines, read from made-up kernel files."""
import errno
import importlib.util
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("health", ROOT / "admin" / "health.py")
health = importlib.util.module_from_spec(spec)
spec.loader.exec_module(health)


class HealthTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        self.drive = self.root / "drive"
        self.drive.mkdir()
        for name, value in (("SYS", self.root / "sys"), ("PROC", self.root / "proc")):
            patch = mock.patch.object(health, name, str(value))
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.dict(health.LOW_VOLTAGE, {"last": None})
        patch.start()
        self.addCleanup(patch.stop)

    def put(self, path, text):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(f"{text}\n")

    def sensor(self, n, name, **files):
        self.put(f"sys/class/hwmon/hwmon{n}/name", name)
        for file, value in files.items():
            self.put(f"sys/class/hwmon/hwmon{n}/{file}", value)

    def mount(self, state, block="devices/pci/nvme0/nvme0n1/nvme0n1p1", options="rw"):
        self.put("proc/self/mountinfo", f"1 0 0:1 / / rw - overlay overlay rw\n2 1 259:2 /x {self.drive} {options} - ext4 /dev/x {state}")
        (self.root / "sys" / block).mkdir(parents=True)
        (self.root / "sys/dev/block").mkdir(parents=True)
        (self.root / "sys/dev/block/259:2").symlink_to(self.root / "sys" / block)

    def content(self, free=10**11):
        room = mock.Mock(f_bavail=free, f_blocks=10**12, f_frsize=1)
        with mock.patch.object(health.os, "statvfs", return_value=room):
            return health.storage(str(self.drive), "content", "Content drive")

    def test_what_a_machine_does_not_report_is_left_out(self):
        self.assertEqual([health.power(), health.heat(), health.memory(), health.uptime()], [None] * 4)
        self.assertEqual({r["id"] for r in health.report(str(self.drive))} - {"system"}, {"content"})

    def test_low_voltage_now_and_earlier(self):
        self.sensor(1, "rpi_volt", in0_lcrit_alarm=0)
        self.assertEqual(health.power()["level"], "ok")
        self.sensor(1, "rpi_volt", in0_lcrit_alarm=1)
        self.assertIn("right now", health.power()["text"])
        with mock.patch.object(health.time, "sleep", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            health.watch()
        self.sensor(1, "rpi_volt", in0_lcrit_alarm=0)
        self.assertLess(time.monotonic() - health.LOW_VOLTAGE["last"], 60)
        self.assertEqual((health.power()["level"], "minute ago" in health.power()["text"]), ("warn", True))

    def test_heat_and_the_fan(self):
        self.sensor(0, "cpu_thermal", temp1_input=44650)
        self.sensor(4, "pwmfan", fan1_input=0)
        self.sensor(5, "nvme", temp1_input=95000)            # not the processor
        self.assertEqual((health.heat()["level"], health.heat()["text"]), ("ok", "The processor is at 45 \u00b0C, the fan is off."))
        self.sensor(0, "cpu_thermal", temp1_input=81000)
        self.assertEqual(health.heat()["level"], "warn")
        self.sensor(0, "cpu_thermal", temp1_input="not a number")
        self.assertIsNone(health.heat())

    def test_a_drive_that_takes_no_writes_is_the_one_real_failure(self):
        self.mount("ro,errors=remount-ro")
        self.assertEqual(self.content()["level"], "bad")

    def test_newer_kernels_leave_rw_in_place_after_an_error(self):
        self.mount("rw,emergency_ro")
        self.assertEqual(self.content()["level"], "bad")

    def test_a_drive_that_refuses_a_write_is_found_by_trying(self):
        for number, broken in ((errno.EIO, True), (errno.EACCES, False), (errno.ENOSPC, False), (errno.EROFS, False)):
            with mock.patch.object(health.tempfile, "TemporaryFile", side_effect=OSError(number, "")):
                self.assertEqual(health.broken(str(self.drive)), broken, number)
        self.assertFalse(health.broken(str(self.drive)))
        with mock.patch.object(health, "broken", return_value=True):
            self.assertEqual(health.report(str(self.drive), probe=True)[0]["level"], "bad")
            self.assertEqual(health.report(str(self.drive))[0]["level"], "ok")

    def test_a_healthy_drive_a_service_may_not_write_to_is_healthy(self):
        self.mount("rw", options="ro,noatime")
        row = self.content()
        self.assertEqual((row["level"], "an NVMe drive" in row["text"]), ("ok", True), row)

    def test_a_card_a_full_drive_and_recorded_errors(self):
        self.mount("rw", block="devices/mmc/mmcblk0/mmcblk0p2")
        self.assertIn("an SD card", self.content()["text"])
        self.assertEqual(self.content(free=10**9)["level"], "warn")
        self.put("sys/fs/ext4/mmcblk0p2/errors_count", 3)
        self.assertIn("3 errors", self.content()["text"])

    def test_a_drive_that_is_gone(self):
        self.assertEqual(health.storage(str(self.root / "gone"), "content", "Content drive")["level"], "bad")

    def test_little_memory(self):
        self.put("proc/meminfo", "MemTotal:       8000000 kB\nMemFree: 1 kB\nMemAvailable:    6000000 kB")
        self.assertEqual(health.memory()["level"], "ok")
        self.put("proc/meminfo", "MemTotal:       8000000 kB\nMemAvailable:    100000 kB")
        self.assertEqual(health.memory()["level"], "warn")

    def test_doctor_runs_it_and_fails_only_for_a_drive(self):
        env = {**os.environ, "FAREDGE_SYS": str(self.root / "sys"), "FAREDGE_PROC": str(self.root / "proc")}
        self.sensor(1, "rpi_volt", in0_lcrit_alarm=1)
        run = [sys.executable, str(ROOT / "admin" / "health.py")]
        out = subprocess.run([*run, str(self.drive)], env=env, capture_output=True, text=True, check=False)
        self.assertEqual((out.returncode, "WARN" in out.stdout), (0, True), out)
        self.assertEqual(subprocess.run([*run, str(self.root / "gone")], env=env, capture_output=True, check=False).returncode, 1)


if __name__ == "__main__":
    unittest.main()
