"""Unit tests for the Files page (files/). Standard library only."""
import importlib
import json
import os
import shutil
import struct
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTAINER = ('<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
             '<rootfiles><rootfile full-path="b.opf"/></rootfiles></container>')
PACKAGE = ('{}<package xmlns="http://www.idpf.org/2007/opf">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Field Notes</dc:title>'
           "<dc:creator>A. Writer</dc:creator><dc:language>en</dc:language><dc:subject>camping</dc:subject></metadata></package>")


def pdf(title, author):
    parts = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
             b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 99 99]>>", f"<</Title({title})/Author({author})/Keywords(water, repair)>>".encode()]
    out, at = b"%PDF-1.4\n", []
    for n, part in enumerate(parts, 1):
        at.append(len(out))
        out += b"%d 0 obj" % n + part + b"endobj\n"
    table = b"".join(b"%010d 00000 n \n" % a for a in at)
    return out + b"xref\n0 5\n0000000000 65535 f \n" + table + \
        b"trailer<</Size 5/Root 1 0 R/Info 4 0 R>>\nstartxref\n%d\n%%%%EOF" % len(out)


def epub(path, before=""):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("META-INF/container.xml", CONTAINER)
        z.writestr("b.opf", PACKAGE.format(before))


class FilesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "zim"
        for name in ("files/pdfs", "files/books", "maps"):
            (self.root / name).mkdir(parents=True)
        os.environ.update({"ZIM_DIR": str(self.root), "FILES_CATALOG": str(Path(self.tmp.name) / "catalog.json"),
                           "BOX_NAMES": "box.example.com"})
        sys.path.insert(0, str(ROOT / "files"))
        self.addCleanup(sys.path.remove, str(ROOT / "files"))
        for name in ("server", "shelf"):
            sys.modules.pop(name, None)
        self.server = importlib.import_module("server")
        self.addCleanup(sys.modules.pop, "server", None)      # ask/ has a module of the same name
        self.shelf = self.server.shelf

    def items(self):
        return {i["path"]: i for i in self.shelf.scan(str(self.root))}

    @unittest.skipUnless(shutil.which("pdfinfo"), "pdfinfo is not installed")
    def test_a_pdf_is_described_by_its_own_information(self):
        (self.root / "files/pdfs/a.pdf").write_bytes(pdf("Pump manual", "Example Co"))
        item = self.items()["files/pdfs/a.pdf"]
        self.assertEqual((item["title"], item["author"], item["pages"], item["tags"], item["category"]),
                         ("Pump manual", "Example Co", 1, ["water", "repair"], "pdfs"))

    def test_a_reader_that_gives_up_is_asked_again_later(self):
        (self.root / "files/pdfs/a.pdf").write_bytes(b"%PDF-1.4")
        for signal in ("ABRT", "KILL"):
            tool = Path(self.tmp.name) / signal
            tool.write_text(f"#!/bin/sh\nkill -{signal} $$\n")
            tool.chmod(0o755)
            with unittest.mock.patch.object(self.shelf, "PDFINFO", str(tool)), self.assertRaises(self.shelf.Unread):
                self.shelf.read_pdf(str(self.root / "files/pdfs/a.pdf"))

    def test_what_is_sent_follows_what_is_shown(self):
        self.assertEqual(json.loads(self.server.served), self.server.shown)
        self.server.publish([{"path": "files/a.txt", "source": "files", "title": "\u00e9t\u00e9"}])
        self.assertEqual(json.loads(self.server.served), self.server.shown)

    @unittest.skipUnless(shutil.which("pdfinfo"), "pdfinfo is not installed")
    def test_a_title_a_program_made_up_is_not_used(self):
        (self.root / "files/pdfs/well_pump.pdf").write_bytes(pdf("Microsoft Word - x.doc", ""))
        self.assertEqual(self.items()["files/pdfs/well_pump.pdf"]["title"], "well pump")

    def test_an_epub_is_described_by_its_package(self):
        epub(self.root / "files/books/n.epub")
        item = self.items()["files/books/n.epub"]
        self.assertEqual((item["title"], item["author"], item["language"], item["tags"], item["kind"]),
                         ("Field Notes", "A. Writer", "en", ["camping"], "book"))

    def test_damaged_and_hostile_files_are_listed_by_name(self):
        (self.root / "files/pdfs/broken.pdf").write_bytes(b"not a pdf")
        (self.root / "files/books/broken.epub").write_bytes(b"not a zip")
        epub(self.root / "files/books/bomb.epub", '<!DOCTYPE x [<!ENTITY a "b">]>')
        items = self.items()
        self.assertEqual([items[p]["title"] for p in ("files/pdfs/broken.pdf", "files/books/broken.epub", "files/books/bomb.epub")],
                         ["broken", "broken", "bomb"])

    def test_nested_entries_do_not_multiply(self):
        deep = "<dc:s>" * 20000 + "x" * 200_000 + "</dc:s>" * 20000
        with zipfile.ZipFile(self.root / "files/books/deep.epub", "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("META-INF/container.xml", CONTAINER)
            z.writestr("b.opf", PACKAGE.format("").replace("<dc:title>", deep + "<dc:title>"))
        start = time.monotonic()
        self.assertEqual(self.items()["files/books/deep.epub"]["title"], "Field Notes")
        self.assertLess(time.monotonic() - start, 5)

    def test_a_pdf_that_could_not_be_read_is_tried_again(self):
        (self.root / "files/pdfs/a.pdf").write_bytes(pdf("Pump manual", ""))
        self.shelf.PDFINFO = "/nonexistent"
        before = self.shelf.scan(str(self.root))
        self.assertEqual(before[0]["title"], "a")
        self.shelf.PDFINFO = "/bin/echo"        # now there is a tool (what it says does not matter here)
        self.assertNotEqual(self.shelf.scan(str(self.root), before)[0]["stamp"], before[0]["stamp"])

    @unittest.skipIf(os.geteuid() == 0, "root can read everything")
    def test_a_file_the_box_may_not_read_says_so_until_it_may(self):
        path = self.root / "files/a.txt"
        path.write_text("x")
        path.chmod(0)
        before = self.shelf.scan(str(self.root))
        self.assertTrue(before[0]["unreadable"])
        path.chmod(0o644)
        self.assertNotIn("unreadable", self.shelf.scan(str(self.root), before)[0])

    def test_a_long_look_shows_what_it_has_found_and_keeps_the_rest(self):
        for name in "ab":
            (self.root / f"files/{name}.txt").write_text("x")
        before, told = self.shelf.scan(str(self.root)), []
        self.shelf.SHOW_EVERY = -1
        self.shelf.scan(str(self.root), before, told.append)
        self.assertEqual(told, [])              # nothing new, nothing to show
        (self.root / "files/a.txt").write_text("changed")
        self.shelf.scan(str(self.root), before, told.append)
        self.assertEqual([[i["path"] for i in t] for t in told], [["files/a.txt", "files/b.txt"]])

        def full(items):
            raise OSError("no space left")
        self.assertEqual(len(self.shelf.scan(str(self.root), before, full)), 2)

    def test_a_pdf_reader_that_is_killed_is_tried_again(self):
        (self.root / "files/pdfs/a.pdf").write_bytes(pdf("Pump manual", ""))
        killed = Path(self.tmp.name) / "killed"
        killed.write_text("#!/bin/sh\nkill -9 $$\n")
        killed.chmod(0o755)
        self.shelf.PDFINFO = str(killed)
        self.assertIn("-retry", self.shelf.scan(str(self.root))[0]["stamp"])

    def test_a_catalogue_that_could_not_be_written_is_written_later(self):
        (self.root / "files/a.txt").write_text("x")
        good, self.server.CATALOG = self.server.CATALOG, "/nonexistent/catalog.json"
        with self.assertRaises(OSError):
            self.server.refresh()
        self.server.CATALOG = good
        self.assertTrue(self.server.refresh())
        self.assertTrue(Path(good).exists())

    def test_the_description_beside_a_file_wins(self):
        epub(self.root / "files/books/n.epub")
        (self.root / "files/books/n.epub.json").write_text(json.dumps({"title": "My title", "category": "Outdoors", "tags": ["x", 5, None],
                                                                       "author": ["not text"]}))
        items = self.items()
        self.assertEqual(list(items), ["files/books/n.epub"])       # the description is not a document itself
        item = items["files/books/n.epub"]
        self.assertEqual((item["title"], item["category"], item["tags"], item["author"]), ("My title", "Outdoors", ["x", "5"], "A. Writer"))

    def test_links_hidden_files_and_other_types_are_left_out(self):
        (Path(self.tmp.name) / "secret.pdf").write_bytes(b"x")
        (self.root / "files/link.pdf").symlink_to(Path(self.tmp.name) / "secret.pdf")
        (self.root / "files/dir").symlink_to(self.tmp.name)
        for name in (".hidden.pdf", "page.html", "drawing.svg", "run.sh"):
            (self.root / "files" / name).write_text("x")
        self.assertEqual(self.items(), {})

    def test_maps_and_collections_are_in_the_same_catalogue(self):
        head = bytearray(127)
        head[:8] = b"PMTiles\x03"
        head[101] = 15
        struct.pack_into("<4i", head, 102, -1053000000, 395000000, -1046000000, 400000000)
        (self.root / "maps/denver.pmtiles").write_bytes(head)
        (self.root / "maps/new.downloading.pmtiles").write_bytes(head)
        (self.root / "knots_2026-10.zim").write_bytes(b"x")
        (self.root / "library.xml").write_text('<library><book path="knots_2026-10.zim" title="Knots" creator="W" articleCount="7"/>'
                                               '<book path="../../etc/gone.zim" title="Gone"/></library>')
        items = self.items()
        self.assertEqual(sorted(items), ["knots_2026-10.zim", "maps/denver.pmtiles"])
        self.assertEqual((items["maps/denver.pmtiles"]["box"], items["maps/denver.pmtiles"]["zoom"]), ([-105.3, 39.5, -104.6, 40.0], 15))
        self.assertEqual((items["knots_2026-10.zim"]["title"], items["knots_2026-10.zim"]["articles"]), ("Knots", 7))

    def test_a_file_is_read_again_only_when_it_or_its_description_changes(self):
        epub(self.root / "files/books/n.epub")
        first = self.shelf.scan(str(self.root))
        self.shelf.READERS = {"epub": lambda path: {"title": "Read again"}}
        self.assertEqual(self.shelf.scan(str(self.root), first), first)
        (self.root / "files/books/n.epub.json").write_text("{}")
        self.assertEqual(self.shelf.scan(str(self.root), first)[0]["title"], "Read again")

    def test_the_catalogue_is_kept_and_written_only_on_change(self):
        (self.root / "files/a.txt").write_text("x")
        self.assertTrue(self.server.refresh())
        self.assertFalse(self.server.refresh())
        self.assertEqual([i["path"] for i in json.loads(Path(self.server.CATALOG).read_text())["items"]], ["files/a.txt"])
        (self.root / "files/a.txt").unlink()
        self.assertTrue(self.server.refresh())
        self.assertEqual(json.loads(Path(self.server.CATALOG).read_text())["items"], [])

    def test_only_catalogued_documents_and_only_the_boxs_names(self):
        (self.root / "files/pdfs/été 1.pdf").write_bytes(b"x")
        (self.root / "files/pdfs/x.html").write_bytes(b"x")
        self.server.refresh()
        web = ThreadingHTTPServer(("127.0.0.1", 0), self.server.Handler)
        self.addCleanup(web.server_close)
        self.addCleanup(web.shutdown)
        threading.Thread(target=web.serve_forever, daemon=True).start()

        def code(path, **headers):
            request = urllib.request.Request(f"http://127.0.0.1:{web.server_address[1]}{path}", headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=5) as reply:
                    return reply.status
            except urllib.error.HTTPError as err:
                with err:
                    return err.code
        self.assertEqual(code("/check", **{"X-Forwarded-Uri": "/pdfs/%C3%A9t%C3%A9%201.pdf"}), 200)
        for bad in ("/pdfs/x.html", "/pdfs/../../library.xml", "/", "/pdfs/%2e%2e/a.pdf"):
            self.assertEqual(code("/check", **{"X-Forwarded-Uri": bad}), 404, bad)
        self.assertEqual(code("/api/catalog", Host="box.example.com"), 200)
        self.assertEqual(code("/api/catalog", Host="evil.example.net"), 421)
        self.assertEqual(code("/"), 200)


if __name__ == "__main__":
    unittest.main()
