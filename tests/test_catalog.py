"""Unit tests for the console's catalogue and content-list actions (admin/admin.py). Standard library only."""
import importlib.util
import json
import os
import stat
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "admin"))      # admin.py brings in health.py from its own folder

ENTRY_XML = """  <entry>
    <id>urn:uuid:{n}</id><title>{title}</title><updated>2026-10-18T00:00:00Z</updated>
    <summary>About {title}</summary><language>eng</language><name>x</name><flavour>maxi</flavour><category>wikipedia</category>
    <link type="text/html" href="https://browse.example/content/x" />
    <link rel="http://opds-spec.org/acquisition/open-access" type="application/x-zim" href="{href}" length="{size}" />
  </entry>
"""
FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/terms/" xmlns:thr="http://purl.org/syndication/thread/1.0">
  <title>t</title><totalResults>{total}</totalResults><startIndex>0</startIndex>
{entries}</feed>"""
GOOD = ENTRY_XML.format(n=1, title="Knots by Wikipedia", size=14094336,
                        href="https://lb.download.example/zim/wikipedia/wikipedia_en_knots_maxi_2026-10.zim.meta4")
OTHER = ENTRY_XML.format(n=2, title="A Library of &lt;b&gt;Knots&lt;/b&gt; &amp;amp; more", size=27945984,
                         href="https://lb.download.example/zim/other/zimgit-knots_en_2024-08.zim.meta4")
ODD = ENTRY_XML.format(n=3, title="No usable link", size=5, href="https://lb.download.example/zim/../../etc/passwd")
LANGUAGES = FEED.format(total=2, entries="""  <entry><title>English</title><dc:language>eng</dc:language><thr:count>9</thr:count></entry>
  <entry><title>French</title><dc:language>fra</dc:language><thr:count>3</thr:count></entry>
  <entry><title>Bad</title><dc:language>../x</dc:language></entry>
""")
CATEGORIES = FEED.format(total=2, entries="  <entry><title>wikipedia</title></entry>\n  <entry><title>stack_exchange</title></entry>\n")


class FakeCatalog(BaseHTTPRequestHandler):
    """Stands in for Kiwix's catalogue. `mode` changes what it answers; `seen` records what was asked."""
    mode, seen = "ok", []

    def do_GET(self):
        FakeCatalog.seen.append(self.path)
        if self.mode == "down":
            return self.send_error(503)
        if self.mode == "entities":
            body = '<?xml version="1.0"?><!DOCTYPE f [<!ENTITY a "aaaa">]><feed xmlns="http://www.w3.org/2005/Atom">&a;</feed>'
        elif self.mode == "garbage":
            body = "<feed"
        elif self.path.startswith("/catalog/v2/languages"):
            body = LANGUAGES
        elif self.path.startswith("/catalog/v2/categories"):
            body = CATEGORIES
        else:
            body = FEED.format(total=57, entries=GOOD + OTHER + ODD)
        data = body.encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class CatalogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls.tmp.name)
        for name in ("state", "zim", "cache"):
            (tmp / name).mkdir()
        (tmp / "zim" / "wikipedia_en_knots_maxi_2026-10.zim").write_bytes(b"x" * 10)
        (tmp / "state" / "content-list").write_text("wikipedia/wikipedia_en_knots_maxi\nother/zimgit-knots_en\n../../etc/passwd\n")
        cls.calls = tmp / "calls"
        fake = tmp / "fake-faredge"
        fake.write_text(f'#!/bin/sh\necho "$*" >> "{cls.calls}"\nprintf \'\\033[1;32m==>\\033[0m did %s\\n\' "$*"\n')
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        cls.upstream = ThreadingHTTPServer(("127.0.0.1", 0), FakeCatalog)
        threading.Thread(target=cls.upstream.serve_forever, daemon=True).start()
        os.environ.update({
            "FAREDGE_STATE_DIR": str(tmp / "state"), "FAREDGE_HISTORY": str(tmp / "history.log"),
            "ZIM_DIR": str(tmp / "zim"), "FAREDGE_CMD": str(fake),
            "FAREDGE_LOCK_FILE": str(tmp / "faredge.flock"), "CACHE_DIRECTORY": str(tmp / "cache"),
            "KIWIX_CATALOG": f"http://127.0.0.1:{cls.upstream.server_address[1]}",
        })
        spec = importlib.util.spec_from_file_location("admin_catalog", ROOT / "admin" / "admin.py")
        cls.admin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.admin)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), cls.admin.Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.cache = tmp / "cache"

    @classmethod
    def tearDownClass(cls):
        for server in (cls.server, cls.upstream):
            server.shutdown()
            server.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        FakeCatalog.mode, FakeCatalog.seen = "ok", []
        self.admin.FEEDS.clear()
        self.admin.FETCHED.clear()
        self.admin.ACTIONS_TAKEN.clear()
        for f in self.cache.iterdir():
            f.unlink()
        if self.calls.exists():
            self.calls.unlink()

    def get(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=30) as r:   # noqa: S310
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read())

    def post(self, path, body=None, header=True):
        headers = {"X-Requested-With": "faredge"} if header else {}
        data = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method="POST", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:   # noqa: S310
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read())

    def ran(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    # ---- reading the catalogue
    def test_entries_are_listed_with_the_name_the_installer_downloads_by(self):
        code, page = self.get("/api/catalog?q=knots&lang=eng")
        self.assertEqual(code, 200)
        self.assertEqual([i["entry"] for i in page["items"]], ["wikipedia/wikipedia_en_knots_maxi", "other/zimgit-knots_en"])
        first = page["items"][0]
        self.assertEqual((first["title"], first["size"], first["updated"], first["language"]),
                         ("Knots by Wikipedia", 14094336, "2026-10-18", "eng"))
        self.assertEqual(page["total"], 57)
        self.assertFalse(page["stale"])

    def test_a_re_issued_edition_is_followed_by_name(self):
        """Kiwix gives a second edition in the same month a letter: _2026-09b.zim."""
        link = self.admin.ZIM_LINK.search("https://lb.download.example/zim/zimit/nhs.uk_en_medicines_2026-09b.zim.meta4")
        self.assertEqual(link.groups(), ("zimit", "nhs.uk_en_medicines"))
        self.assertIsNone(self.admin.ZIM_LINK.search("https://lb.download.example/zim/zimit/x_2026-09bb.zim"))

    def test_the_next_page_is_counted_in_kiwix_entries_not_in_the_ones_shown(self):
        page = self.get("/api/catalog?start=40")[1]
        self.assertEqual(len(page["items"]), 2)                 # the third entry cannot be updated by name
        self.assertEqual((page["skipped"], page["next"], page["more"], page["total"]), (1, 80, False, 57))
        self.assertTrue(self.get("/api/catalog")[1]["more"])    # 40 of 57

    def test_a_start_that_only_looks_like_a_number_is_ignored(self):
        code, page = self.get("/api/catalog?start=%C2%B2")       # a superscript two: a digit to str.isdigit, not to int()
        self.assertEqual((code, page["start"]), (200, 0))

    def test_searches_do_not_push_out_the_copy_an_offline_box_shows_first(self):
        self.get("/api/catalog")
        self.get("/api/catalog/filters")
        self.admin.FETCHES_PER_MINUTE, limit = 1000, self.admin.FETCHES_PER_MINUTE
        self.addCleanup(setattr, self.admin, "FETCHES_PER_MINUTE", limit)
        for n in range(60):
            self.get(f"/api/catalog?q=search{n}")
        self.assertLessEqual(len([f for f in self.cache.iterdir() if not f.name.startswith("catalog-keep-")]), 41)
        self.admin.FEEDS.clear()
        FakeCatalog.mode = "down"
        self.assertTrue(self.get("/api/catalog")[1]["stale"])
        self.assertEqual(len(self.get("/api/catalog/filters")[1]["languages"]), 2)

    def test_visitors_cannot_make_the_box_fetch_without_limit(self):
        for n in range(self.admin.FETCHES_PER_MINUTE + 10):
            self.get(f"/api/catalog?q=flood{n}")
        self.assertEqual(len(FakeCatalog.seen), self.admin.FETCHES_PER_MINUTE)
        self.assertEqual(self.get("/api/catalog?q=one-more")[0], 502)

    def test_text_from_the_catalogue_is_passed_on_as_text(self):
        title = self.get("/api/catalog")[1]["items"][1]["title"]
        self.assertEqual(title, "A Library of <b>Knots</b> &amp; more")      # the page shows it with textContent

    def test_only_checked_values_reach_kiwix(self):
        self.get("/api/catalog?q=" + "a" * 300 + "&lang=../../x&category=a%20b%26c=1&start=-5&count=9999&extra=1")
        asked = FakeCatalog.seen[-1]
        self.assertTrue(asked.startswith("/catalog/v2/entries?count=40&start=0&q=" + "a" * 80), asked)
        for unwanted in ("lang=", "category=", "extra", "9999", "a" * 81):
            self.assertNotIn(unwanted, asked)
        self.get("/api/catalog?lang=fra&category=stack_exchange&start=40")
        self.assertEqual(FakeCatalog.seen[-1], "/catalog/v2/entries?count=40&start=40&lang=fra&category=stack_exchange")

    def test_a_repeated_search_does_not_ask_kiwix_again(self):
        self.get("/api/catalog?q=knots")
        self.get("/api/catalog?q=knots")
        self.assertEqual(len(FakeCatalog.seen), 1)

    def test_filters_list_languages_and_categories(self):
        code, f = self.get("/api/catalog/filters")
        self.assertEqual(code, 200)
        self.assertEqual(f["languages"], [{"code": "eng", "name": "English"}, {"code": "fra", "name": "French"}])
        self.assertEqual(f["categories"], ["wikipedia", "stack_exchange"])

    def test_an_unreachable_catalogue_is_reported_when_there_is_no_copy(self):
        for mode in ("down", "garbage", "entities"):
            FakeCatalog.mode = mode
            self.admin.FEEDS.clear()
            code, body = self.get("/api/catalog?q=" + mode)
            self.assertEqual(code, 502, mode)
            self.assertIn("could not be reached", body["message"])

    def test_the_last_copy_is_shown_when_the_catalogue_goes_away(self):
        self.get("/api/catalog?q=knots")
        self.admin.FEEDS.clear()                    # as after a restart: only the copy on disk is left
        FakeCatalog.mode = "down"
        code, page = self.get("/api/catalog?q=knots")
        self.assertEqual(code, 200)
        self.assertTrue(page["stale"])
        self.assertEqual(len(page["items"]), 2)

    def test_status_shows_the_list_and_free_space(self):
        status = self.get("/api/status")[1]
        self.assertEqual(status["list"], ["wikipedia/wikipedia_en_knots_maxi", "other/zimgit-knots_en"])
        self.assertGreater(status["free"], 0)

    # ---- the downloads list
    def write_queue(self, text):
        path = Path(os.environ["FAREDGE_STATE_DIR"]) / "queue"
        path.write_text(text)
        self.addCleanup(path.unlink)

    def test_the_queue_is_shown_with_what_is_on_disk_now(self):
        self.write_queue("wikipedia/wikipedia_en_knots_maxi\tdownloading\twikipedia_en_knots_maxi_2026-10.zim\t40\t\n"
                         "other/zimgit-knots_en\tfailed\tzimgit-knots_en_2024-08.zim\t1000\tnot enough space: needs 1.0GB more, 5MB free\n"
                         "wikipedia/removed-since\tdone\tremoved-since_2026-01.zim\t5\t\n")
        status = self.get("/api/status")[1]
        first, second = status["queue"]                          # the third is no longer on the list
        # Nothing holds the lock in this test, so a line that says "downloading" was cut off.
        self.assertEqual((first["state"], first["have"], first["total"]), ("interrupted", 10, 40))
        self.assertEqual((second["state"], second["have"], second["note"]), ("failed", 0, "not enough space: needs 1.0GB more, 5MB free"))
        self.assertEqual((status["needed"], status["unsized"]), (30 + 1000, 0))

    def test_a_collection_added_since_the_update_is_shown_as_waiting(self):
        self.write_queue("wikipedia/wikipedia_en_knots_maxi\tcurrent\twikipedia_en_knots_maxi_2026-10.zim\t10\t\n")
        status = self.get("/api/status")[1]
        added = status["queue"][1]
        self.assertEqual((added["entry"], added["state"]), ("other/zimgit-knots_en", "queued"))
        self.assertEqual(added["note"], "added since the last update")
        self.assertEqual((status["needed"], status["unsized"]), (0, 1))     # its size is not known yet, and the page says so

    def test_queue_lines_that_are_not_plain_are_left_out(self):
        entry = "wikipedia/wikipedia_en_knots_maxi"
        self.write_queue("../../etc/passwd\tqueued\t\t\t\n"
                         f"{entry}\texploded\t\t\t\n"
                         f"{entry}\tfailed\t../../etc/shadow\t{'9' * 5000}\t" + "n" * 500 + "\n"
                         f"{entry}\tdone\t\t\t\n"                    # the same collection twice: the first line counts
                         "not a line at all\n\n")
        rows = [r for r in self.get("/api/status")[1]["queue"] if r["entry"] == entry]
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["state"], rows[0]["file"], rows[0]["have"], rows[0]["total"], len(rows[0]["note"])),
                         ("failed", "", 0, 0, 200))

    def test_no_queue_file_is_an_empty_list(self):
        status = self.get("/api/status")[1]
        self.assertEqual((status["queue"], status["needed"]), ([], 0))

    # ---- changing the list
    def test_adding_and_removing_run_the_command_with_the_entry(self):
        code, body = self.post("/api/content/add", {"entry": "wikipedia/wikipedia_en_all_mini"})
        self.assertEqual((code, body["ok"]), (200, True))
        self.assertEqual(body["message"], "did content add wikipedia/wikipedia_en_all_mini")
        self.post("/api/content/remove", {"entry": "other/zimgit-knots_en"})
        self.assertEqual(self.ran(), ["content add wikipedia/wikipedia_en_all_mini", "content remove other/zimgit-knots_en"])

    def test_list_changes_need_the_header_and_no_password(self):
        entry = {"entry": "wikipedia/wikipedia_en_all_mini"}
        self.assertEqual(self.post("/api/content/remove", entry, header=False)[0], 403)
        self.assertEqual(self.post("/api/content/add", entry, header=False)[0], 403)
        self.assertEqual(self.ran(), [])
        self.assertEqual(self.post("/api/content/add", entry)[0], 200)
        self.assertEqual(self.post("/api/content/remove", entry)[0], 200)
        self.assertEqual(self.ran(), ["content add wikipedia/wikipedia_en_all_mini", "content remove wikipedia/wikipedia_en_all_mini"])

    def test_the_home_page_and_the_curated_list_are_served(self):
        with urllib.request.urlopen(self.base + "/home", timeout=30) as r:   # noqa: S310
            page = r.read().decode()
        self.assertIn("Knowledge, when you need it", page)
        self.assertNotIn("innerHTML", page)                                 # everything is inserted as text
        code, curated = self.get("/api/curated")
        self.assertEqual(code, 200)
        entries = [item["entry"] for group in curated["groups"] for item in group["items"]]
        self.assertGreater(len(entries), 20)
        for entry in entries:                                               # every curated entry is one the box will accept
            self.assertTrue(self.admin.ENTRY.fullmatch(entry), entry)
        for group in curated["groups"]:
            for item in group["items"]:
                self.assertTrue(item["title"] and item["about"] and item["size"] > 0, item)

    def test_entries_that_are_not_plain_names_are_refused(self):
        bad = ["../etc/passwd", "wikipedia/../../x", "wikipedia/a b", "wikipedia/a;rm -rf /", "wikipedia", "a/b/c",
               "wikipedia/-rf", "wikipedia/" + "a" * 300, "wikipedia/x\n", "wikipedia/x\nKIWIX_BASE=http://evil", "", 5,
               ["wikipedia/x"], None]
        for entry in bad:
            self.assertEqual(self.post("/api/content/add", {"entry": entry})[0], 400, entry)
        for body in (b"", b"not json", b"[]", b'"x"', b"[" * 900, b'{"entry": "a/b"}' + b" " * 2000):
            self.assertEqual(self.post("/api/content/remove", body)[0], 400, body[:20])
        self.assertEqual(self.ran(), [])
        self.assertEqual(self.post("/api/content/add", {"entry": "wikipedia/ok"})[0], 200)

    def test_unknown_list_actions_do_not_exist(self):
        self.assertEqual(self.post("/api/content/update", {"entry": "a/b"})[0], 404)
        self.assertEqual(self.post("/api/content", {"entry": "a/b"})[0], 404)
        self.assertEqual(self.post("/api/add", {"entry": "a/b"})[0], 404)


if __name__ == "__main__":
    unittest.main()
