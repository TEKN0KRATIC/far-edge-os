"""Copying to and from a drive (part of install.sh), with small stand-ins for collections and maps."""
import hashlib
import os
import re
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = (ROOT / "install.sh").read_text()


def part(first, last):
    return re.search(rf"^{re.escape(first)}.*?^{re.escape(last)}$", SOURCE, re.M | re.S).group(0)


PART = part("# ---- copying by drive ----", "# ---- end of copying by drive ----")
AREAS = part("valid_area() {", "}") + "\n" + part("read_areas() {", "}")
PAGE_PART = part("# ---- drives on the Manage page ----", "# ---- end of drives on the Manage page ----")
RULES = "\n".join(re.findall(r"^(?:ENTRY_RE|MAX_ENTRIES|MAP_NAME_RE|MAP_BBOX_RE)=.*$", SOURCE, re.M))


def collection(text):
    body = b"ZIM" + (text * 40).encode()
    return body + hashlib.md5(body).digest()      # noqa: S324  (how the format itself ends)


class DriveTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for name in ("a", "b"):
            (self.dir / name / "maps").mkdir(parents=True)
        (self.dir / "usb").mkdir()
        self.put("a", "knots_2026-10.zim", collection("knots"))
        self.put("a", "med_en_2026-09.zim", collection("old medicine"))
        self.put("a", "med_en_2026-09b.zim", collection("medicine"))
        self.put("a", "maps/town.pmtiles", b"map of the town")
        (self.dir / "a/maps/areas").write_text("town -74.5,40.5,-74.0,41.0 13\n")
        self.lists = {"a": "wikipedia/knots other/med_en", "b": ""}

    def put(self, box, name, data):
        (self.dir / box / name).write_bytes(data)

    def run_on(self, box, command, free="99999999999", kind="exfat"):
        zims = self.lists[box]
        script = f"""set -euo pipefail
{RULES}
D={self.dir}; ZIM_DIR=$D/{box}; MAPS_DIR=$ZIM_DIR/maps; MAPS_LIST=$MAPS_DIR/areas
CONF=/etc/hostname; CONTENT=sample; ZIMS=({zims}); FORCE=1
LIST_LOCK=$D/list-lock; PMTILES_BIN=$D/pmtiles
printf '#!/bin/bash\\n[[ "$1" == verify ]] && grep -q "^map of" "$2"\\n' > $PMTILES_BIN; chmod +x $PMTILES_BIN
die() {{ echo "xx $*"; exit 1; }}; log() {{ echo "== $*"; }}; warn() {{ echo "!! $*"; }}; history() {{ echo "$*" >> $D/history; }}
human() {{ echo "$1 bytes"; }}; need_root() {{ :; }}; acquire_lock() {{ :; }}
on_exit() {{ :; }}; secure_library() {{ :; }}; maps_dir_ready() {{ :; }}
rebuild_library() {{ echo "rebuilt without: ${{SUPERSEDED:-}}"; ls $ZIM_DIR >> $D/seen; }}
kiwix-manage() {{ if [[ "$(head -c 3 "$3")" == ZIM ]]; then echo "<book >" > "$1"; else return 1; fi; }}
 saved_list() {{ echo "{zims}"; }}; save_list() {{ echo "$*" > $D/saved; }}
save_areas() {{ cat > $D/areas.new; mv $D/areas.new $MAPS_LIST; }}
area_current() {{ [[ -f "$MAPS_DIR/$1.pmtiles" && ! -e "$MAPS_DIR/$1.refresh" ]]; }}; chown() {{ :; }}
df() {{ case "$1" in --output=fstype) echo {kind} ;; *) echo {free} ;; esac; }}
{AREAS}
{PART}
{command}
"""
        run = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, check=False)   # noqa: S607
        self.assertEqual(run.stderr, "", run.stdout)
        saved = self.dir / "saved"
        if saved.exists():
            self.lists[box] = saved.read_text().strip()
            saved.unlink()
        self.assertEqual(list(self.dir.rglob(".copying-*")), [])
        return run.returncode, run.stdout

    def test_everything_goes_over_and_arrives_whole(self):
        self.assertEqual(self.run_on("a", "cmd_export $D/usb")[0], 0)
        usb = self.dir / "usb/far-edge"
        check = subprocess.run(["sha256sum", "-c", "SHA256SUMS"], cwd=usb, capture_output=True, text=True, check=False)   # noqa: S607
        self.assertEqual((check.returncode, check.stdout.count(": OK")), (0, 3), check)
        self.assertTrue(all(p.stat().st_mode & 0o004 for p in usb.rglob("*")))        # anyone can read them
        self.assertFalse((usb / "zim/med_en_2026-09.zim").exists())                # only the newest edition
        code, said = self.run_on("b", "cmd_import $D/usb")
        self.assertEqual((code, "3 copied" in said, "rebuilt" in said), (0, True, True), said)
        for name in ("knots_2026-10.zim", "med_en_2026-09b.zim", "maps/town.pmtiles", "maps/areas"):
            self.assertEqual((self.dir / "a" / name).read_bytes(), (self.dir / "b" / name).read_bytes(), name)
        self.assertEqual(sorted(self.lists["b"].split()), ["other/med_en", "wikipedia/knots"])
        code, said = self.run_on("b", "cmd_import $D/usb")
        self.assertEqual((code, "0 copied, 3 not needed" in said, "rebuilt" in said), (0, True, True), said)       # not in the library yet
        (self.dir / "b/library.xml").write_text("knots_2026-10.zim med_en_2026-09b.zim")
        self.assertNotIn("rebuilt", self.run_on("b", "cmd_import $D/usb")[1])

    def test_a_second_export_adds_only_what_is_new(self):
        self.run_on("a", "cmd_export $D/usb wikipedia/knots")
        self.assertFalse((self.dir / "usb/far-edge/maps/town.pmtiles").exists())
        said = self.run_on("a", "cmd_export $D/usb")[1]
        self.assertIn("2 copied, 1 already there", said)
        self.assertEqual((self.dir / "usb/far-edge/zim/content-list").read_text().split(), ["wikipedia/knots", "other/med_en"])

    def test_a_damaged_file_is_refused_and_the_old_edition_stays(self):
        self.run_on("a", "cmd_export $D/usb")
        self.put("b", "med_en_2026-01.zim", b"what the box had")
        for name in ("zim/med_en_2026-09b.zim", "maps/town.pmtiles"):
            file = self.dir / "usb/far-edge" / name
            data = bytearray(file.read_bytes())
            data[9] ^= 1
            file.write_bytes(data)
        code, said = self.run_on("b", "cmd_import $D/usb")
        self.assertEqual((code, said.count("damaged"), "1 copied" in said), (1, 2, True), said)
        self.assertTrue((self.dir / "b/med_en_2026-01.zim").exists())
        self.assertFalse((self.dir / "b/med_en_2026-09b.zim").exists() or (self.dir / "b/maps/town.pmtiles").exists())

    def test_loose_files_are_checked_by_the_sum_they_carry(self):
        (self.dir / "usb/good_2026-10.zim").write_bytes(collection("good"))
        (self.dir / "usb/bad_2026-10.zim").write_bytes(collection("bad")[:-1] + b"x")
        (self.dir / "usb/notes.zim").write_bytes(b"x")
        (self.dir / "usb/link_2026-10.zim").symlink_to("/etc/hostname")
        code, said = self.run_on("b", "cmd_import $D/usb")
        self.assertEqual(sorted(p.name for p in (self.dir / "b").glob("*.zim")), ["good_2026-10.zim"], said)
        self.assertEqual((code, self.lists["b"], said.count("Left out")), (1, "", 2), said)
        self.assertIn("updates will not replace it", said)

    def test_a_newer_edition_replaces_and_an_older_one_does_not(self):
        self.run_on("a", "cmd_export $D/usb")
        self.put("b", "med_en_2026-09.zim", b"older")
        self.put("b", "knots_2026-11.zim", b"newer")
        said = self.run_on("b", "cmd_import $D/usb")[1]
        self.assertEqual(sorted(p.name for p in (self.dir / "b").glob("*.zim")), ["knots_2026-11.zim", "med_en_2026-09b.zim"], said)

    def test_a_newer_edition_that_is_still_downloading_is_kept(self):
        self.run_on("a", "cmd_export $D/usb")
        self.put("b", "knots_2026-12.zim", b"the first half")
        self.put("b", "knots_2026-12.zim.part", b"")
        self.put("b", "knots_2026-02.zim", b"old")
        said = self.run_on("b", "cmd_import $D/usb")[1]
        self.assertEqual(sorted(p.name for p in (self.dir / "b").glob("knots*")),
                         ["knots_2026-10.zim", "knots_2026-12.zim", "knots_2026-12.zim.part"], said)
        self.assertIn("rebuilt without: knots_2026-02.zim", said)
        self.assertIn("knots_2026-02.zim", (self.dir / "seen").read_text())       # the library was made before it was deleted

    def test_something_else_with_a_right_checksum_replaces_nothing(self):
        self.put("b", "knots_2026-02.zim", b"old")
        body = b"not a collection" * 20
        (self.dir / "usb/knots_2027-01.zim").write_bytes(body + hashlib.md5(body).digest())      # noqa: S324
        code, said = self.run_on("b", "cmd_import $D/usb")
        self.assertEqual((code, "not a collection Kiwix can read" in said, "rebuilt" in said), (1, True, False), said)
        self.assertEqual([p.name for p in (self.dir / "b").glob("*.zim")], ["knots_2026-02.zim"])

    def test_links_planted_on_the_drive_are_not_written_through(self):
        victim = self.dir / "victim"
        victim.write_text("precious")
        for folder in ("", "zim", "maps"):
            place = self.dir / "usb/far-edge" / folder
            place.mkdir(parents=True, exist_ok=True)
            (place / ".copying-1234").symlink_to(victim)
        for name in ("README.txt", "SHA256SUMS", "zim/content-list", "zim/knots_2026-10.zim", "maps/areas"):
            (self.dir / "usb/far-edge" / name).symlink_to(victim)
        self.assertEqual(self.run_on("a", "cmd_export $D/usb")[0], 0)
        self.assertEqual(victim.read_text(), "precious")
        self.assertFalse(any(p.is_symlink() for p in (self.dir / "usb").rglob("*")))

    def test_names_cannot_send_codes_to_the_terminal(self):
        (self.dir / "usb/x\x1b]0;owned\x07_2026-10.zim").write_bytes(b"x")
        (self.dir / "usb/good_2026-10.zim").write_bytes(collection("good"))
        self.assertNotIn("\x1b", self.run_on("b", "cmd_import $D/usb")[1])

    def test_maps_go_by_their_date_and_a_number_is_a_name_too(self):
        (self.dir / "a/maps/areas").write_text("town -74.5,40.5,-74.0,41.0 13\n13 -74.5,40.5,-74.0,41.0 9\n")
        self.put("a", "maps/13.pmtiles", b"map of 13")
        self.run_on("a", "cmd_export $D/usb")
        self.assertEqual((self.dir / "usb/far-edge/maps/areas").read_text(), (self.dir / "a/maps/areas").read_text())
        self.run_on("b", "cmd_import $D/usb")
        there, here = self.dir / "usb/far-edge/maps/town.pmtiles", self.dir / "b/maps/town.pmtiles"
        self.assertEqual(int(there.stat().st_mtime), int(here.stat().st_mtime))
        (self.dir / "usb/far-edge/SHA256SUMS").unlink()
        there.write_bytes(b"map of the town, older")
        os.utime(there, (1, 1))
        (self.dir / "b/maps/town.refresh").touch()
        self.run_on("b", "cmd_import $D/usb")
        self.assertEqual((here.read_bytes(), (self.dir / "b/maps/town.refresh").exists()), (b"map of the town", True))
        there.write_bytes(b"map of the town, newer")
        os.utime(there, (2000000000, 2000000000))
        self.run_on("b", "cmd_import $D/usb")
        self.assertEqual(here.read_bytes(), b"map of the town, newer")

    def test_a_newer_map_of_another_box_keeps_its_own_line(self):
        self.put("b", "maps/town.pmtiles", b"map of another town")
        (self.dir / "b/maps/areas").write_text("town 1,1,2,2 9\n")
        os.utime(self.dir / "b/maps/town.pmtiles", (2000000000, 2000000000))
        self.run_on("b", "cmd_export $D/usb")
        self.assertEqual(self.run_on("a", "cmd_export $D/usb")[0], 0)
        maps = self.dir / "usb/far-edge/maps"
        self.assertEqual(((maps / "areas").read_text(), (maps / "town.pmtiles").read_bytes()), ("town 1,1,2,2 9\n", b"map of another town"))

    def test_an_edition_replaced_on_the_drive_goes(self):
        self.run_on("a", "cmd_export $D/usb")
        self.put("a", "knots_2026-11.zim", collection("new knots"))
        self.run_on("a", "cmd_export $D/usb")
        self.assertEqual(sorted(p.name for p in (self.dir / "usb/far-edge/zim").glob("*.zim")),
                         ["knots_2026-11.zim", "med_en_2026-09b.zim"])
        self.assertNotIn("2026-10", (self.dir / "usb/far-edge/SHA256SUMS").read_text())

    def test_an_import_of_only_what_was_named(self):
        self.run_on("a", "cmd_export $D/usb")
        code, out = self.run_on("b", "cmd_import $D/usb wikipedia/knots maps/town nosuch")
        self.assertEqual(code, 1)
        self.assertIn("!! Not on the drive: nosuch", out)
        self.assertIn("2 copied", out)
        self.assertEqual(sorted(p.name for p in (self.dir / "b").rglob("*.*")), ["knots_2026-10.zim", "town.pmtiles"])

    def test_drives_that_cannot_hold_it(self):
        code, said = self.run_on("a", "cmd_export $D/usb", free="50000100")
        self.assertEqual((code, "too small" in said), (1, True), said)
        with (self.dir / "a/knots_2026-10.zim").open("wb") as big:
            big.truncate(4294967296)                                               # takes no room: it is all holes
        code, said = self.run_on("a", "cmd_export $D/usb", kind="vfat")
        self.assertEqual((code, "FAT32" in said), (1, True), said)

    def test_a_list_on_the_drive_cannot_name_other_places(self):
        zim = self.dir / "usb/far-edge/zim"
        zim.mkdir(parents=True)
        (zim / "good_2026-10.zim").write_bytes(collection("good"))
        (zim / "content-list").write_text("../../etc/good\n$(id)/good\nother/good\n")
        maps = self.dir / "usb/far-edge/maps"
        maps.mkdir()
        (maps / "areas").write_text("../up 1,1,2,2 3\nwide -999,0,1,1 3\n")
        (maps / "up.pmtiles").write_bytes(b"map of up")
        self.run_on("b", "cmd_import $D/usb")
        self.assertEqual(self.lists["b"], "other/good")
        self.assertEqual(list((self.dir / "b/maps").iterdir()), [])


class DriveJobTest(unittest.TestCase):
    """The copy the Manage page starts: found again by its id, run on its own, and the drive always unmounted at the end."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for name in ("state", "admin", "usb"):
            (self.dir / name).mkdir()
        (self.dir / "admin/drives.py").write_text(f"""import json, os, sys, time
D = {str(self.dir)!r}; what = sys.argv[1]; mark = D + "/mounted"
open(D + "/calls", "a").write(" ".join(sys.argv[1:3]).strip() + "\\n")
def slow(name):
    if os.path.exists(D + "/slow-" + name):
        open(D + "/in-" + name, "w").close(); time.sleep(3)
if what == "look":
    slow("look"); print(json.dumps(dict(looked=1, given=True, drives=[])))
elif what == "tell": print("aaaaaaaaaaaa  STICK"); print("1 drive found.")
elif what == "tidy":
    if os.path.exists(D + "/stuck"): sys.exit(1)
    if os.path.exists(mark): os.unlink(mark)
elif sys.argv[2] == "0" * 12: sys.exit("That drive is not there any more.")
else:
    theirs = sys.argv[2] == "1" * 12
    slow("open")
    if not theirs: open(mark, "w").close()
    print(D + "/usb", "STICK", "theirs" if theirs else "ours", sep="\\n")
""")
        self.script("printf '\\033[1;32m==>\\033[0m Done: 2 copied, 0 already there. Unmount the drive before you unplug it.\\n'")

    def script(self, copying):
        """The faredge command, with only this part in it; copying is what "import" and "export" do."""
        path = self.dir / "faredge"
        path.write_text(f"""#!/bin/bash
set -euo pipefail
D={self.dir}; STATE_DIR=$D/state; SRC_DIR=$D; ZIM_DIR=$D; DRIVES_DIR=""; CONF=/etc/hostname; CONTENT=sample
die() {{ echo "xx $*"; exit 1; }}; log() {{ echo "== $*"; }}; need_root() {{ :; }}; lock_held() {{ [[ -e $D/busy ]]; }}
lock_busy_message() {{ echo busy; }}; lock_held_at() {{ ! flock -sn "$1" true; }}
put() {{ printf '%s\\n' "$2" > "$STATE_DIR/$1"; }}; get() {{ cat "$STATE_DIR/$1" 2>/dev/null || true; }}
{PAGE_PART.replace("/run/faredge-drive.flock", str(self.dir / "lock"))}
# To press Stop at a chosen moment: slow-<name> holds the job there.
held_at() {{ if [[ -e "$D/slow-$1" ]]; then touch "$D/in-$1"; sleep 2 || true; fi; }}
eval "$(declare -f drive_job | sed '1s/drive_job/write_job/')"; drive_job() {{ write_job "$@"; held_at "$1"; }}
eval "$(declare -f drive_said | sed '1s/drive_said/last_said/')"; drive_said() {{ held_at said; last_said; }}
if [[ -e $D/broken ]]; then drive_list_now() {{ exit 3; }}; fi
case "$1" in
  drive) shift; cmd_drive "$@" ;;
  _run-drive) shift; run_drive "$@" ;;
  *) drive_wanted; echo "$* job=${{DRIVE_JOB:-}}" >> $D/calls; {copying} ;;
esac
""")
        path.chmod(0o755)

    def drive(self, *args):
        run = subprocess.run([str(self.dir / "faredge"), "drive", *args], capture_output=True, text=True, timeout=60, check=False)   # noqa: S603
        self.assertEqual(run.stderr, "")
        return run.returncode, run.stdout

    def job(self, *states):
        for _ in range(200):
            lines = (self.dir / "state/drive-job").read_text().split("\n")
            if lines[0] in states:
                return lines
            time.sleep(0.05)
        self.fail(f"still {lines}")
        return None

    def calls(self):
        return (self.dir / "calls").read_text().split("\n")[:-1]

    def reached(self, name):
        for _ in range(200):
            if (self.dir / name).exists():
                return
            time.sleep(0.05)
        self.fail(name)

    def test_an_export_from_start_to_end(self):
        self.assertEqual(self.drive("export", "a" * 12, "wikipedia/knots", "maps/town")[0], 0)
        self.assertEqual(self.job("done")[:5],
                         ["done", "export", "a" * 12, "STICK", "Done: 2 copied, 0 already there. You can unplug the drive."])
        self.assertEqual(self.calls(), ["open " + "a" * 12, f"export {self.dir}/usb wikipedia/knots maps/town job=1", "look", "tidy"])
        self.assertFalse((self.dir / "mounted").exists())
        self.assertEqual(self.drive("stop"), (1, "xx Nothing is being copied.\n"))
        self.drive("look")                              # another drive may be in now: what was said is about the last one
        self.assertEqual((self.dir / "state/drive-job").read_text().strip(), "")

    def test_a_drive_the_computer_mounted_is_left_mounted(self):
        self.assertEqual(self.drive("import", "1" * 12)[0], 0)
        self.assertTrue(self.job("done")[4].endswith("Unmount the drive on the computer before you unplug it."))

    def test_a_drive_that_is_gone(self):
        self.assertEqual(self.drive("import", "0" * 12), (1, "xx That drive is not there any more.\n"))
        self.assertFalse([c for c in self.calls() if c.startswith("import")])

    def test_a_copy_that_fails_says_why_and_unmounts_the_drive(self):
        self.script("echo '!! Refused knots: damaged.'; echo '== Copying'; echo 'xx 1 could not be copied; see the lines above.'; exit 1")
        self.drive("export", "a" * 12)
        self.assertEqual(self.job("failed")[4], "Refused knots: damaged. 1 could not be copied. You can unplug the drive.")
        self.assertFalse((self.dir / "mounted").exists())

    def test_it_never_says_unplug_while_the_drive_is_in_use(self):
        (self.dir / "stuck").touch()
        self.drive("export", "a" * 12)
        self.assertTrue(self.job("done")[4].endswith("shut the box down before you unplug it."))

    def test_stopping_ends_the_copy_and_unmounts_the_drive(self):
        self.script("trap 'exit 130' TERM; sleep 50 | cat")
        self.assertEqual(self.drive("import", "a" * 12), (0, "== Copying has started. Watch it on the Manage page.\n"))
        self.assertEqual(self.drive("look")[1], "xx A copy to or from a drive is running. Wait for it to finish, or stop it.\n")
        began = time.monotonic()
        self.assertEqual(self.drive("stop")[0], 0)
        self.assertEqual(self.job("stopped")[4], "Stopped. What was copied before is kept. You can unplug the drive.")
        self.assertLess(time.monotonic() - began, 10)
        self.assertFalse((self.dir / "mounted").exists())

    def test_stopping_while_the_drive_is_being_opened(self):
        (self.dir / "slow-open").touch()
        with subprocess.Popen([str(self.dir / "faredge"), "drive", "import", "a" * 12], stdout=subprocess.PIPE, text=True) as asked:   # noqa: S603
            self.reached("in-open")
            self.assertEqual(self.drive("stop")[0], 0)
            asked.communicate(timeout=20)
        self.assertEqual(self.job("stopped")[4], "Stopped before anything was copied.")
        self.assertFalse((self.dir / "mounted").exists())
        self.assertFalse([c for c in self.calls() if c.startswith("import")])

    def test_stopping_between_the_opening_and_the_copy(self):
        # Held just before the copy as well, or on a busy computer this copy of no time at all is over before the stop comes.
        for moment, held in (("starting", ("starting", "running")), ("running", ("running",)), ("said", ("said",))):
            for name in ("calls", "in-starting", "in-running", "in-said"):
                (self.dir / name).unlink(missing_ok=True)
            for name in held:
                (self.dir / ("slow-" + name)).touch()
            with subprocess.Popen([str(self.dir / "faredge"), "drive", "export", "a" * 12], stdout=subprocess.PIPE, text=True) as asked:   # noqa: S603
                self.reached("in-" + moment)
                self.assertEqual(self.drive("stop")[0], 0, moment)
                asked.communicate(timeout=20)
            said = self.job("stopped", "done")
            self.assertEqual(said[0], "done" if moment == "said" else "stopped")       # by then, all of it was copied
            if not said[3]:                             # it came before the drive was open: then there is nothing to unplug
                self.assertEqual((moment, said[4]), ("starting", "Stopped before anything was copied."))
            else:
                self.assertTrue(said[4].endswith("You can unplug the drive."), said)
            self.assertFalse((self.dir / "mounted").exists(), moment)
            self.assertEqual(len([c for c in self.calls() if c.startswith("export")]), int(moment == "said"), moment)
            for name in held:
                (self.dir / ("slow-" + name)).unlink()

    def test_an_error_nobody_thought_of_still_unmounts_the_drive(self):
        (self.dir / "broken").touch()
        self.drive("export", "a" * 12)
        self.assertIn("ended with an error", self.job("failed")[4])
        self.assertFalse((self.dir / "mounted").exists())
        (self.dir / "broken").unlink()
        self.assertEqual(self.drive("export", "a" * 12)[0], 0)          # and the next one is not held up
        self.job("done")

    def test_a_copy_the_power_cut_off_is_not_shown_as_running(self):
        job, seen = self.dir / "state/drive-job", self.dir / "state/drives"
        for state in ("starting", "running"):
            for args in (("look",), ("import", "0" * 12)):
                job.write_text(f"{state}\nexport\n{'b' * 12}\nSTICK\n\n")
                (self.dir / "lock.info").write_text("4000000\n")
                (self.dir / "in-look").unlink(missing_ok=True)
                if args == ("look",):
                    (self.dir / "slow-look").touch()
                else:
                    (self.dir / "slow-look").unlink(missing_ok=True)
                with subprocess.Popen([str(self.dir / "faredge"), "drive", *args], stdout=subprocess.PIPE, text=True) as asked:   # noqa: S603
                    if args == ("look",):
                        self.reached("in-look")
                        self.assertEqual(job.read_text().split("\n")[:5],
                                         ["failed", "export", "b" * 12, "STICK", "The copy was cut off. What was copied before is kept."])
                        self.assertEqual(self.drive("stop"), (1, "xx Nothing is being copied.\n"))
                    asked.communicate(timeout=20)
                self.assertNotEqual(job.read_text().split("\n")[0], state)
        self.assertTrue(seen.exists())

    def test_the_real_command_asks_before_it_copies(self):
        source = (ROOT / "install.sh").read_text()
        for what in ("export", "import"):
            self.assertRegex(source, rf"\n  {what}\) +shift; drive_wanted; cmd_{what} ")

    def test_stopping_when_it_is_nearly_over_changes_nothing(self):
        (self.dir / "slow-look").touch()
        self.drive("export", "a" * 12)
        self.reached("in-look")
        self.drive("stop")
        self.assertTrue(self.job("done", "stopped")[4].endswith("You can unplug the drive."))
        self.assertFalse((self.dir / "mounted").exists())
        self.assertIn("tidy", self.calls())

    def test_two_people_at_once(self):
        self.script("sleep 2; echo '== Done: 1 copied.'")
        for gap in (0, 0.01, 0.05, 0.3):
            (self.dir / "calls").unlink(missing_ok=True)
            asked = []
            for what in ("import", "export"):
                asked.append(subprocess.Popen([str(self.dir / "faredge"), "drive", what, "a" * 12], stdout=subprocess.PIPE,   # noqa: S603
                                              stderr=subprocess.STDOUT, text=True))
                time.sleep(gap)
            said = [a.communicate(timeout=40)[0] for a in asked]
            self.job("done")
            began = [s for s in said if s.startswith("== Copying has started")]
            ran = [c for c in self.calls() if c.endswith("job=1")]
            self.assertEqual(len(began), len(ran), (gap, said, ran))           # nobody is told that a copy started which did not
            self.assertFalse([s for s in said if "mv:" in s], said)

    def test_only_an_id_and_plain_names_get_through(self):
        for bad in (["import"], ["import", "/dev/sda1"], ["export", "../../etc"], ["import", "a" * 12, "../x"], ["import", "a" * 12, "-rf"],
                    ["export", "a" * 12, "maps/../x"], ["import", "a" * 12, "two words"], ["export", "a" * 12, "a/b/c"], ["format"], []):
            self.assertEqual(self.drive(*bad)[0], 1, bad)
        (self.dir / "busy").touch()
        self.assertEqual(self.drive("import", "a" * 12), (1, "xx busy\n"))
        self.assertFalse((self.dir / "calls").exists())

    def test_a_look(self):
        self.assertEqual(self.drive("look"), (0, "aaaaaaaaaaaa  STICK\n1 drive found.\n"))
        self.assertIn('"drives"', (self.dir / "state/drives").read_text())


if __name__ == "__main__":
    unittest.main()
