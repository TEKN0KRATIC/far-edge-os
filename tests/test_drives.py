"""Which drives the box offers for copying (admin/drives.py). What matters most: never the disk it runs from."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "admin"))
import drives  # noqa: E402


def part(name, number, kind="exfat", label="STICK", point=None, **more):
    return {"name": name, "path": "/dev/" + name, "maj:min": number, "type": "part", "rm": False, "hotplug": True, "tran": None,
            "fstype": kind, "label": label, "uuid": "u-" + name, "size": 64_000_000_000, "ro": False, "mountpoint": point, **more}


def disk(name, *parts, tran="usb", **more):
    return {"name": name, "path": "/dev/" + name, "maj:min": "8:0", "type": "disk", "rm": False, "hotplug": tran == "usb",
            "tran": tran, "fstype": None, "label": None, "uuid": None, "size": 64_000_000_000, "ro": False, "mountpoint": None,
            "children": list(parts), **more}


class FindTest(unittest.TestCase):
    def found(self, devices, table=(), folder="", own=(), numbers=None, fixed=()):
        with mock.patch.object(drives, "device_of", lambda p: (numbers or {}).get(p, "")):
            return drives.find(folder, own, list(table), devices, set(fixed))

    def test_a_stick_that_nobody_mounted(self):
        one = self.found([disk("sda", part("sda1", "8:1"))])
        self.assertEqual([(d["device"], d["at"], d["label"], d["kind"], d["free"]) for d in one],
                         [("/dev/sda1", "", "STICK", "exfat", None)])
        self.assertRegex(one[0]["id"], r"^[0-9a-f]{12}$")

    def test_another_stick_in_the_same_port_has_another_id(self):
        first = self.found([disk("sda", part("sda1", "8:1"))])[0]["id"]
        self.assertEqual(first, self.found([disk("sda", part("sda1", "8:1"))])[0]["id"])
        self.assertNotEqual(first, self.found([disk("sda", part("sda1", "8:1", uuid="another"))])[0]["id"])

    def test_never_the_disk_the_box_runs_from(self):
        spare = part("sda3", "8:3")
        for name, table, own in (
                ("the system", [("8:2", "/", "ext4", False)], {}),
                ("the start-up files", [("8:2", "/boot/firmware", "vfat", False)], {}),
                ("the content, wherever it is mounted", [("8:2", "/mnt/content", "ext4", False)], {"/srv/zim": "8:2"}),
                ("some other service's data", [("8:2", "/srv/data", "ext4", False)], {})):
            devices = [disk("sda", part("sda1", "8:1", "vfat"), part("sda2", "8:2", "ext4"), spare)]
            self.assertEqual(self.found(devices, table, own=list(own), numbers=own), [], name)
        self.assertEqual(self.found([disk("sda", part("sda1", "8:1", "swap", point="[SWAP]"), spare)]), [], "swap")

    def test_content_on_an_encrypted_or_joined_disk(self):
        inner = part("vault", "253:0", "ext4", type="crypt")
        devices = [disk("sda", part("sda1", "8:1", "crypto_LUKS", children=[inner]), part("sda2", "8:2"))]
        self.assertEqual(self.found(devices, [("253:0", "/srv/zim", "ext4", False)], own=["/srv/zim"], numbers={"/srv/zim": "253:0"}), [])

    def test_content_or_system_on_file_systems_without_a_device_number_of_their_own(self):
        for kind in ("btrfs", "zfs_member"):               # the mount table says "0:40" there, not the partition's number
            for point in ("/srv/zim", "/", None):
                devices = [disk("sda", part("sda1", "8:1", kind, point=point), part("sda2", "8:2", "ext4"))]
                table = [("0:40", point or "/x", kind, False)]
                self.assertEqual(self.found(devices, table, own=["/srv/zim"], numbers={"/srv/zim": "0:40"}), [])
        several = part("sda1", "8:1", "ext4", mountpoints=[None, "/srv/other"])
        self.assertEqual(self.found([disk("sda", several, part("sda2", "8:2"))]), [])

    def test_a_disk_the_computer_is_set_up_to_use(self):
        devices = [disk("sda", part("sda1", "8:1", "ext4", partuuid="pp"), part("sda2", "8:2", partlabel="x", label="My Disk"))]
        self.assertEqual(len(self.found(devices)), 2)
        for line in ("UUID=u-sda1", "LABEL=STICK", "PARTUUID=pp", "/dev/sda1", "/dev/disk/by-uuid/u-sda1", '"UUID=u-sda1"',
                     "LABEL=My\\040Disk"):
            with tempfile.NamedTemporaryFile("w", suffix="fstab") as f:
                f.write(f"# a comment\n\nproc /proc proc defaults 0 0\n{line} /mnt/nas ext4 defaults 0 2\n")
                f.flush()
                self.assertEqual(self.found(devices, fixed=drives.listed_disks(f.name)), [], line)
        self.assertEqual(self.found(devices, [("8:1", "/mnt/nas", "ext4", False)]), [])       # mounted by hand, for something
        self.assertEqual(drives.listed_disks("/nothing/here"), set())

    def test_an_installer_stick_is_still_a_stick(self):
        devices = [disk("sda", part("sda1", "8:1", "iso9660"), part("sda2", "8:2", "vfat"))]
        self.assertEqual([d["device"] for d in self.found(devices)], ["/dev/sda2"])

    def test_only_drives_that_can_be_unplugged_and_kinds_that_people_use(self):
        self.assertEqual(self.found([disk("nvme0n1", part("nvme0n1p1", "259:1", "ext4"), tran="nvme")]), [])
        self.assertEqual(self.found([{**disk("loop0", part("loop0p1", "7:1")), "type": "loop"}]), [])
        for kind in ("crypto_LUKS", "linux_raid_member", "LVM2_member", "swap", None):
            self.assertEqual(self.found([disk("sda", part("sda1", "8:1", kind))]), [], kind)
        whole = {**disk("sdb"), "fstype": "vfat", "label": "NO TABLE", "uuid": "w"}       # a stick formatted without partitions
        self.assertEqual([d["device"] for d in self.found([whole])], ["/dev/sdb"])

    def test_one_a_desktop_has_mounted(self):
        one = self.found([disk("sda", part("sda1", "8:1"))], [("8:1", "/media/ann/STICK", "exfat", True)])
        self.assertEqual([(d["at"], d["device"], d["read_only"]) for d in one], [("/media/ann/STICK", "/dev/sda1", True)])

    def test_in_docker_only_what_is_mounted_below_the_folder(self):
        table = [("0:50", "/", "overlay", False), ("259:2", "/drives", "ext4", False), ("8:1", "/drives/MY STICK", "exfat", False),
                 ("0:60", "/drives/auto", "autofs", False),
                 ("0:61", "/drives/share", "nfs4", False), ("259:2", "/drives/own", "ext4", False), ("8:1", "/drivesother", "exfat", False)]
        # lsblk in a container sees the computer's disks, but cannot know what is mounted there.
        one = self.found([], table, "/drives", ["/srv/zim"], {"/srv/zim": "259:2"})
        self.assertEqual([(d["at"], d["device"]) for d in one], [("/drives/MY STICK", ""), ("/drives/share", "")])

    def test_a_container_does_not_ask_about_the_computers_disks(self):
        with mock.patch.object(drives.os.path, "exists", lambda p: p == "/.dockerenv"), \
                mock.patch.object(drives.subprocess, "run", side_effect=AssertionError("asked")):
            self.assertEqual(drives.disks(), [])

    def test_a_drive_is_listed_once(self):
        both = self.found([disk("sda", part("sda1", "8:1"))], [("8:1", "/media/STICK", "exfat", False)], "/media")
        self.assertEqual(len(both), 1)

    def test_names_cannot_carry_codes(self):
        one = self.found([disk("sda", part("sda1", "8:1", label="\x1b[2J<b>x\n" + "y" * 200))])[0]
        self.assertTrue(one["label"].isprintable())
        self.assertLessEqual(len(one["label"]), 60)

    def test_the_mount_table(self):
        with tempfile.NamedTemporaryFile("w", suffix="mounts") as f:
            f.write("36 35 8:1 / /media/MY\\040STICK rw,nosuid shared:1 - exfat /dev/sda1 ro,uid=0\n"
                    "37 35 8:2 / /a rw - ext4 /dev/sda2 rw\nnot a line\n")
            f.flush()
            self.assertEqual(drives.mounts(f.name), [("8:1", "/media/MY STICK", "exfat", True), ("8:2", "/a", "ext4", False)])
        self.assertTrue(drives.mounts())           # this computer's own can be read


class ReadTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.usb, self.box = Path(tmp.name) / "usb", Path(tmp.name) / "box"
        for folder in (self.usb / "far-edge/zim", self.usb / "far-edge/maps", self.box / "maps"):
            folder.mkdir(parents=True)

    def rows(self):
        return {r["name"]: r["here"] for r in drives.read(str(self.usb), str(self.box))}

    def test_what_is_new_and_what_is_here_already(self):
        zim = self.usb / "far-edge/zim"
        for name in ("knots_2026-10.zim", "med_2026-09.zim", "med_2026-09b.zim", "old_2025-01.zim", "same_2026-01.zim", "cut_2026-01.zim"):
            (zim / name).write_bytes(b"x")
        (zim / "cut_2026-01.zim.part").touch()
        for name in ("med_2026-09.zim", "old_2025-06.zim", "same_2026-01.zim"):
            (self.box / name).write_bytes(b"x")
        self.assertEqual(self.rows(), {"knots": "no", "med": "older", "old": "newer", "same": "same"})

    def test_maps_go_by_their_date(self):
        maps = self.usb / "far-edge/maps"
        (maps / "areas").write_text("town 1,1,2,2 12\nhills 1,1,2,2 12\nsea 1,1,2,2 12\n../../etc 1,1,2,2 9\ngone 1,1,2,2 9\n")
        for name, there, here in (("town", 1000, None), ("hills", 5000, 1000), ("sea", 1001, 1000)):
            (maps / f"{name}.pmtiles").write_bytes(b"m")
            os.utime(maps / f"{name}.pmtiles", (there, there))
            if here:
                (self.box / f"maps/{name}.pmtiles").write_bytes(b"m")
                os.utime(self.box / f"maps/{name}.pmtiles", (here, here))
        self.assertEqual(self.rows(), {"maps/town": "no", "maps/hills": "older", "maps/sea": "same"})
        os.utime(self.box / "maps/sea.pmtiles", (9000, 9000))
        self.assertEqual(self.rows()["maps/sea"], "newer")
        (self.box / "maps/areas").write_text("hills 5,5,6,6 12\nsea 1,1,2,2 12\n")
        self.assertEqual(self.rows()["maps/hills"], "other")

    def test_a_list_that_is_no_file_is_not_opened(self):
        areas = self.usb / "far-edge/maps/areas"
        os.mkfifo(areas)
        self.assertEqual(self.rows(), {})                 # (opening it would wait for ever)
        areas.unlink()
        areas.mkdir()
        self.assertEqual(self.rows(), {})
        areas.rmdir()
        os.mkfifo(self.usb / "pipe")
        for target in (self.usb / "pipe", "/dev/zero", "/etc/passwd"):
            areas.symlink_to(target)
            self.assertEqual(self.rows(), {}, target)
            areas.unlink()
        (self.usb / "far-edge/maps").rmdir()
        (self.usb / "real").mkdir()
        (self.usb / "real/areas").write_text("town 1,1,2,2 12\n")
        (self.usb / "real/town.pmtiles").touch()
        (self.usb / "far-edge/maps").symlink_to(self.usb / "real")
        self.assertEqual(self.rows(), {})

    def test_links_and_loose_files(self):
        (self.usb / "far-edge/zim/link_2026-01.zim").symlink_to("/etc/passwd")
        self.assertEqual(self.rows(), {})
        loose = self.usb.parent / "loose"
        loose.mkdir()
        (loose / "knots_2026-10.zim").write_bytes(b"x")
        (loose / "notes.txt").touch()
        self.assertEqual([r["file"] for r in drives.read(str(loose), str(self.box))], ["knots_2026-10.zim"])
        self.assertEqual(drives.read(str(loose / "nothing"), str(self.box)), [])


class MountTest(unittest.TestCase):
    """Nothing stays mounted, however it ends. A file stands in for the mount."""
    def start(self, slow, *args):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.mark = Path(tmp.name) / "mounted"
        script = f"""import os, sys, time
sys.path.insert(0, {str(ROOT / "admin")!r}); import drives, signal
mark = {str(self.mark)!r}; signal.signal(signal.SIGTERM, drives.stopped)
def run(*c):
    if c[0] == "mount": open(mark, "w").close(); {"time.sleep(20)" if slow == "mount" else "pass"}
    elif c[0] == "umount" and os.path.exists(mark): os.unlink(mark)
    return True
drives.run = run; drives.os.makedirs = lambda *a, **k: None
drives.mounts = lambda: [("8:1", drives.MOUNTS + "/x", "exfat", False)] if os.path.exists(mark) else []
drives.find = lambda *a, **k: [{{"id": "a" * 12, "at": "", "device": "/dev/x", "kind": "exfat", "label": "S", "size": 1, "free": None,
                                "read_only": False}}]
def read(*a):
    {"time.sleep(20)" if slow == "read" else "raise ValueError" if slow == "broken" else "pass"}
    return []
drives.read = read
sys.exit(drives.main({list(args)!r}))"""
        return subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def test_stopped_while_the_drive_is_mounted(self):
        for slow, args in (("read", ["look", "", "/x"]), ("mount", ["open", "a" * 12, "ro", "", "/x"])):
            with self.start(slow, *args) as run:
                for _ in range(100):
                    if self.mark.exists():
                        break
                    time.sleep(0.05)
                self.assertTrue(self.mark.exists())
                run.send_signal(signal.SIGTERM)
                run.communicate(timeout=10)
            self.assertFalse(self.mark.exists(), slow)
            self.assertNotEqual(run.returncode, 0)

    def test_an_error_while_it_is_read(self):
        with self.start("broken", "look", "", "/x") as run:
            run.communicate(timeout=10)
        self.assertFalse(self.mark.exists())

    def test_a_drive_handed_over_stays_mounted_until_it_is_tidied(self):
        with self.start("", "open", "a" * 12, "rw", "", "/x") as run:
            out = run.communicate(timeout=10)[0]
        self.assertEqual(out.split("\n"), [f"/run/faredge-drives/{'a' * 12}", "S", "ours", ""])
        self.assertTrue(self.mark.exists())

    def test_in_words(self):
        found = [{"id": "a" * 12, "label": "STICK", "kind": "exfat", "size": 64e9, "free": 1e9, "opens": True,
                  "items": [{"here": "no"}, {"here": "same"}]}]
        lines = list(drives.told(found))
        self.assertEqual(lines, ["aaaaaaaaaaaa  STICK  (exfat, 64.0 GB, 1.0 GB free): 2 collections and maps, 1 new for this box",
                                 "1 drive found."])
        self.assertEqual(list(drives.told([])), ["No drive was found."])
        self.assertIn("drives", json.dumps({"drives": found}))


if __name__ == "__main__":
    unittest.main()
