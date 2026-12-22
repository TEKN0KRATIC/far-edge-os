"""Unit tests for the check for newer editions (admin/admin.py). Standard library only."""
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "admin"))      # admin.py brings in health.py from its own folder
ROW = '      <a href="{0}">{0}</a>                    2026-10-01 14:03  {1}  \n'
FOLDERS = {
    "/wikipedia/": [("wikipedia_en_knots_maxi_2026-09.zim", "13M"), ("wikipedia_en_knots_maxi_2026-10.zim", "14M"),
                    ("wikipedia_en_knots_maxi_extra_2026-12.zim", "9G"), ("wikipedia_en_medicine_mini_2026-10.zim", "1.5G")],
    "/other/": [("zimgit-water_en_2024-08.zim", "20M"), ("nhs.uk_en_medicines_2026-09.zim", "16M"),
                ("nhs.uk_en_medicines_2026-09b.zim", "17M")],
}


class Publisher(BaseHTTPRequestHandler):
    """Stands in for the publisher's folder listings."""
    down, seen, pages = set(), [], {}

    def do_GET(self):
        Publisher.seen.append(self.path)
        if self.path in self.down:
            return self.send_error(503)
        if self.path not in FOLDERS:
            return self.send_error(404)
        listing = "<html><pre>\n" + "".join(ROW.format(*row) for row in FOLDERS[self.path]) + "</pre></html>"
        data = self.pages.get(self.path, listing).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class EditionsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for name in ("state", "zim", "cache"):
            (self.tmp / name).mkdir()
        self.stored("wikipedia_en_knots_maxi_2026-09.zim", "nhs.uk_en_medicines_2026-09.zim", "zimgit-water_en_2024-08.zim")
        (self.tmp / "state" / "content-list").write_text(
            "wikipedia/wikipedia_en_knots_maxi\nwikipedia/wikipedia_en_medicine_mini\nother/nhs.uk_en_medicines\nother/zimgit-water_en\n../../etc\n")
        Publisher.down, Publisher.seen, Publisher.pages = set(), [], {}
        server = ThreadingHTTPServer(("127.0.0.1", 0), Publisher)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.env = {"FAREDGE_STATE_DIR": str(self.tmp / "state"), "ZIM_DIR": str(self.tmp / "zim"), "CONTENT": "sample",
                    "CACHE_DIRECTORY": str(self.tmp / "cache"), "KIWIX_BASE": f"http://127.0.0.1:{server.server_address[1]}"}
        self.admin = self.start()

    def stored(self, *names):
        for name in names:
            (self.tmp / "zim" / name).write_bytes(b"x")

    def start(self, **more):
        """The console as it is after a start: nothing remembered but what is on disk."""
        with mock.patch.dict(os.environ, {**self.env, **more}):
            spec = importlib.util.spec_from_file_location("admin_editions", ROOT / "admin" / "admin.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        return module

    def look(self, admin=None):
        """Ask, wait for the check in the background, and ask again."""
        admin = admin or self.admin
        admin.editions()
        end = time.time() + 10
        while admin.CHECK_LOCK.locked() and time.time() < end:
            time.sleep(0.01)
        return admin.editions()

    def test_a_newer_edition_is_reported_with_its_size(self):
        found = self.look()
        rows = {i["entry"]: i for i in found["items"]}
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows["wikipedia/wikipedia_en_knots_maxi"],
                         {"entry": "wikipedia/wikipedia_en_knots_maxi", "stored": "2026-09", "newest": "2026-10",
                          "newer": True, "missing": False, "size": 14 * 1024**2})
        self.assertEqual((found["newer"], found["size"], found["ok"], found["checking"]), (2, 31 * 1024**2, True, False))
        self.assertTrue(found["checked"])

    def test_a_re_issue_within_the_month_is_newer(self):
        row = next(i for i in self.look()["items"] if i["entry"] == "other/nhs.uk_en_medicines")
        self.assertEqual((row["stored"], row["newest"], row["newer"]), ("2026-09", "2026-09b", True))

    def test_the_same_edition_and_one_not_downloaded_yet_are_not_updates(self):
        rows = {i["entry"]: i for i in self.look()["items"]}
        self.assertFalse(rows["other/zimgit-water_en"]["newer"])
        waiting = rows["wikipedia/wikipedia_en_medicine_mini"]
        self.assertEqual((waiting["stored"], waiting["newer"]), ("", False))

    def test_an_unfinished_download_does_not_count_as_stored(self):
        self.stored("wikipedia_en_knots_maxi_2026-10.zim", "wikipedia_en_knots_maxi_2026-10.zim.part")
        self.assertEqual(self.look()["items"][0]["stored"], "2026-09")

    def test_the_notice_goes_once_the_new_edition_is_stored_without_another_check(self):
        self.look()
        asked = len(Publisher.seen)
        self.stored("wikipedia_en_knots_maxi_2026-10.zim")
        self.assertEqual(self.look()["newer"], 1)
        self.assertEqual(len(Publisher.seen), asked)

    def test_each_folder_is_read_once_and_not_again_soon_or_after_a_restart(self):
        self.look()
        self.look(self.start())
        self.assertEqual(sorted(Publisher.seen), ["/other/", "/wikipedia/"])

    def test_with_the_publisher_away_the_last_answer_is_kept_and_not_called_new(self):
        first = self.look()
        self.admin.CHECKED.update(tried=None)
        self.admin.CHECKED["known"]["checked"] -= 2 * self.admin.CHECK_EVERY
        Publisher.down = {"/wikipedia/", "/other/"}
        found = self.look()
        self.assertEqual((found["ok"], found["newer"]), (False, first["newer"]))
        self.assertLess(found["checked"], first["checked"])
        asked = len(Publisher.seen)
        self.look()
        self.assertEqual(len(Publisher.seen), asked)            # it is not asked again at once

    def test_one_folder_failing_does_not_hide_the_other(self):
        Publisher.down = {"/other/"}
        found = self.look()
        self.assertEqual((found["ok"], found["newer"], found["checked"]), (False, 1, ""))

    def test_a_copy_that_cannot_be_read_is_looked_up_again(self):
        for text in ("{", "[]", json.dumps({"checked": time.time(), "newest": []}),
                     *(json.dumps({"checked": when, "ok": True, "asked": [], "newest": {}})
                       for when in (float("inf"), float("nan"), 1e20, -5, True, "x", None))):
            (self.tmp / "cache" / "editions.json").write_text(text)
            self.assertEqual(self.look(self.start())["newer"], 2)

    def test_a_clock_that_went_back_does_not_lose_the_last_answer(self):
        self.look()
        path = self.tmp / "cache" / "editions.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "checked": time.time() + 3600}))
        Publisher.down = set(FOLDERS)
        found = self.look(self.start())
        self.assertEqual((found["newer"], found["checked"], found["ok"]), (2, "", False))
        self.assertEqual(self.look(self.start())["newer"], 2)      # and it is still there after the failed check was saved

    def test_odd_values_in_the_copy_are_left_out(self):
        odd = {"wikipedia/wikipedia_en_knots_maxi": "x", "wikipedia/wikipedia_en_medicine_mini": None,
               "other/nhs.uk_en_medicines": [5, 5], "other/zimgit-water_en": ["../../etc/passwd", "x"]}
        (self.tmp / "cache" / "editions.json").write_text(json.dumps(
            {"checked": time.time(), "ok": True, "asked": self.admin.read("content-list").split(), "newest": odd}))
        found = self.look(self.start())
        self.assertEqual((found["newer"], {i["newest"] for i in found["items"]}, Publisher.seen), (0, {""}, []))

    def list_is(self, *entries):
        (self.tmp / "state" / "content-list").write_text("\n".join(entries) + "\n")

    def test_what_the_publisher_does_not_have_is_said_and_not_asked_about_again(self):
        self.list_is("wikipedia/wikipedia_en_knots_maxi", "wikipedia/withdrawn_en_all", "nofolder/gone_en_all")
        self.stored("withdrawn_en_all_2024-01.zim")
        found = self.look()
        self.assertEqual([i["missing"] for i in found["items"]], [False, True, True])
        self.assertEqual((found["ok"], found["newer"], bool(found["checked"])), (True, 1, True))
        asked = len(Publisher.seen)
        self.admin.CHECKED.update(tried=None)
        self.look()
        self.assertEqual(len(Publisher.seen), asked)

    def test_a_page_that_is_not_a_listing_does_not_wipe_what_was_known(self):
        self.look()
        self.admin.CHECKED.update(tried=None)
        self.admin.CHECKED["known"]["checked"] -= 2 * self.admin.CHECK_EVERY
        Publisher.pages = dict.fromkeys(FOLDERS, "<html>Sign in to this network</html>")
        found = self.look()
        self.assertEqual((found["ok"], found["newer"]), (False, 2))

    def test_a_listing_with_every_file_on_one_line_is_read_without_sizes(self):
        Publisher.pages = {f: "".join(f"<a href='{n}'>{n}</a> 5M " for n, _ in rows) for f, rows in FOLDERS.items()}
        found = self.look()
        self.assertEqual((found["ok"], found["newer"], found["size"]), (True, 2, 0))

    def test_a_collection_just_added_is_looked_up_soon_but_not_at_every_request(self):
        self.list_is("other/zimgit-water_en")
        self.look()
        self.list_is("other/zimgit-water_en", "wikipedia/wikipedia_en_knots_maxi")
        self.assertEqual((self.look()["newer"], self.admin.editions()["waiting"], len(Publisher.seen)), (0, True, 1))
        self.admin.CHECKED["tried"] -= self.admin.CHECK_ADDED + 1
        self.assertEqual(self.look()["newer"], 1)

    def test_a_check_that_cannot_start_does_not_block_the_next(self):
        with mock.patch.object(self.admin.threading, "Thread", side_effect=RuntimeError("can't start new thread")):
            self.assertFalse(self.admin.editions()["checking"])
        self.admin.CHECKED.update(tried=None)
        self.assertEqual(self.look()["newer"], 2)

    def test_proxy_mode_stores_nothing_and_asks_nothing(self):
        self.assertEqual(self.look(self.start(CONTENT="proxy"))["items"], [])
        self.assertEqual(Publisher.seen, [])


if __name__ == "__main__":
    unittest.main()
