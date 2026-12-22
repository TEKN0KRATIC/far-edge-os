"""Copying to and from a drive (part of install.sh), with small stand-ins for collections and maps."""
import hashlib
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = (ROOT / "install.sh").read_text()


def part(first, last):
    return re.search(rf"^{re.escape(first)}.*?^{re.escape(last)}$", SOURCE, re.M | re.S).group(0)


PART = part("# ---- copying by drive ----", "# ---- end of copying by drive ----")
AREAS = part("valid_area() {", "}") + "\n" + part("read_areas() {", "}")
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


if __name__ == "__main__":
    unittest.main()
