"""Tests for the box's own index of documents (ask/index.py): stand-in library, real files, no model."""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import unquote

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ask"))
import index   # noqa: E402
import retrieve   # noqa: E402

BOIL = ("Bring clear water to a rolling boil for one minute before drinking it. At altitudes above 6,500 feet, "
        "boil the water for three minutes, then let it cool and keep it in a clean covered container.")
BEANS = "Process green beans in a pressure canner for twenty minutes for pints and twenty five minutes for quarts at ten pounds."


def pdf(*pages):
    """A small, correct PDF with one line of text on each page (none for an empty string: a scan, in effect)."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>",
               f"<< /Type /Pages /Count {len(pages)} /Kids [{' '.join(f'{4 + 2 * n} 0 R' for n in range(len(pages)))}] >>",
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for n, text in enumerate(pages):
        draw = f"BT /F1 4 Tf 10 700 Td ({text}) Tj ET" if text else ""
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 900 792] /Contents {5 + 2 * n} 0 R "
                       "/Resources << /Font << /F1 3 0 R >> >> >>")
        objects.append(f"<< /Length {len(draw)} >>\nstream\n{draw}\nendstream")
    out, places = b"%PDF-1.4\n", []
    for n, body in enumerate(objects, 1):
        places.append(len(out))
        out += f"{n} 0 obj\n{body}\nendobj\n".encode()
    table = "".join(f"{p:010d} 00000 n \n" for p in places)
    return out + (f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{table}trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
                  f"startxref\n{len(out)}\n%%EOF\n").encode()


class Box(BaseHTTPRequestHandler):
    """Enough of kiwix-serve and of the Files service."""
    shelf, files, broken, away = {}, [], False, False

    def do_GET(self):
        code, data = 200, b""
        if self.path.startswith("/catalog/"):
            books = [("Water &amp; more", "_ftindex:no", "water_1"), ("Wikipedia", "_ftindex:yes", "wiki_1"), ("Odd", "", "odd_1")]
            data = "".join(f'<entry><title>{title}</title><tags>{tags}</tags><link type="text/html" href="/content/{name}"/></entry>'
                           for title, tags, name in books).encode()
            code = 500 if self.broken else 200
        elif self.path == "/content/water_1/database.js":
            rows = ",\n".join(repr({"ti": title, "fp": [name]}) for name, (title, _) in self.shelf.items())
            data = f"var DATABASE = [\n{rows},\n];".encode()
        elif self.path.startswith("/content/water_1/files/") and self.away:
            code = 503
        elif self.path.startswith("/content/water_1/files/"):
            data = self.shelf[unquote(self.path.rsplit("/", 1)[1])][1] or b""
            code = 200 if data else 500
        elif self.path == "/files":
            data = json.dumps({"items": self.files}).encode()
        else:
            code = 404
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class IndexTest(unittest.TestCase):
    def setUp(self):
        self.box = type("ThisBox", (Box,), {"shelf": {}, "files": []})
        server = ThreadingHTTPServer(("127.0.0.1", 0), self.box)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        os.mkdir(os.path.join(self.dir, "files"))
        base = f"http://127.0.0.1:{server.server_address[1]}"
        self.index = index.Index(os.path.join(self.dir, "documents.db"), base, base + "/files", os.path.join(self.dir, "files"))

    def own(self, name, data, stamp="1", title="", listed=None):
        with open(os.path.join(self.dir, "files", name), "wb") as f:
            f.write(data)
        self.box.files = [i for i in self.box.files if i["path"] != "files/" + name] + [
            {"path": listed or "files/" + name, "format": name.rsplit(".", 1)[-1], "stamp": stamp, "title": title or name}]

    def titles(self, question):
        return [p["title"] for p in self.index.search(question)]

    @unittest.skipUnless(os.access(index.PDFTOTEXT, os.X_OK), "pdftotext is not installed")
    def test_a_pdf_on_a_shelf_is_found_with_its_page(self):
        self.box.shelf = {"Water (1).pdf": ("Part 1", pdf("Contents", BOIL)), "scan.pdf": ("Old scan of a book", pdf("", "")),
                          "bad.pdf": ("A broken file here", b"not a pdf")}
        self.assertTrue(self.index.sync())
        found = self.index.search("How long should water boil?")
        self.assertEqual([(p["title"], p["page"], p["link"]) for p in found],
                         [("Part 1 (Water & more)", 2, "/content/water_1/files/Water%20%281%29.pdf#page=2")])
        said = self.index.summary()
        self.assertEqual((said["documents"], said["pages"], said["waiting"]), (1, 2, 0))
        self.assertEqual([u["title"] for u in said["unread"]], ["A broken file here", "Old scan of a book"])
        self.assertIn("pictures of pages", said["unread"][1]["why"])

    def test_own_documents_follow_the_files_folder(self):
        self.own("beans.txt", BEANS.encode(), title="Canning notes")
        with zipfile.ZipFile(os.path.join(self.dir, "book.epub"), "w") as z:
            z.writestr("one.xhtml", f"<html><body><p>{BOIL}</p></body></html>")
        with open(os.path.join(self.dir, "book.epub"), "rb") as f:
            self.own("book.epub", f.read(), title="A water book")
        self.index.sync()
        self.assertEqual(self.titles("pressure canner beans"), ["Canning notes"])
        self.assertEqual(self.titles("boiling water altitude"), ["A water book"])
        self.assertEqual(self.index.search("pressure canner beans")[0]["link"], "/files/data/beans.txt")
        self.own("beans.txt", BOIL.encode(), stamp="2", title="Water notes")            # changed
        self.box.files = [i for i in self.box.files if "epub" not in i["path"]]         # and one is gone
        self.index.sync()
        self.assertEqual(self.titles("pressure canner beans"), [])
        self.assertEqual(self.titles("boiling water altitude"), ["Water notes"])

    def test_words_are_looked_up_as_someone_types_them(self):
        self.own("beans.txt", BEANS.encode(), title="Canning notes")
        self.own("again.txt", BEANS.encode(), title="Canning notes, a copy")
        self.own("water.txt", BOIL.encode(), title="Water")
        self.index.sync()
        found = self.index.find("pressure cann")                         # the last word is not finished
        self.assertEqual(len(found), 1)                                   # and the copy is not listed again
        self.assertIn("\x02", found[0]["text"])
        self.assertTrue(found[0]["link"].startswith("/files/data/"))
        for typed in ("boilin", "boili", "boil", "altitud"):
            self.assertEqual([p["title"] for p in self.index.find(typed)], ["Water"], typed)
        self.assertEqual(self.index.find("wate"), self.index.find("water"))
        self.assertEqual(self.index.find("bolt"), [])                     # not "boldly", "boil" or anything else that starts alike
        self.assertEqual(self.index.find("pressure altitude zebra"), [])  # every word has to be there
        self.assertEqual(len(self.index.find("water", limit=1)), 1)
        for odd in ("", " ", '"', "a OR", "NEAR(", "text:", "*", "-x", "\x00", "'; drop table passages"):
            self.index.find(odd)
            self.assertEqual(self.index.problem, "", odd)

    def test_the_same_document_on_two_shelves_is_found_once(self):
        self.own("one.txt", BOIL.encode(), title="Water")
        self.own("two.txt", BOIL.encode(), title="Water again")
        self.index.sync()
        self.assertEqual(len(self.index.search("boiling water altitude")), 1)

    def test_an_emergency_is_not_answered_with_childbirth(self):
        for n in range(60):
            text = f"Stop heavy bleeding after the birth, number {'x' * n}: heavy bleeding stops when the placenta is out."
            self.own(f"birth{n}.txt", text.encode())
        aid = b"Control the bleeding with direct pressure on the wound and a dressing, and a tourniquet if that fails."
        self.own("aid.txt", aid, title="First aid")
        self.index.sync()
        self.assertEqual(self.titles("How do I stop heavy bleeding?")[0], "First aid")
        self.assertEqual(self.titles("My baby is bleeding, how do I stop heavy bleeding?")[0], "First aid")
        for question in ("How do I stop heavy bleeding after a birth?", "How do I stop heavy bleeding after delivery?",
                         "postpartum bleeding"):
            self.assertTrue(self.titles(question)[0].startswith("birth"), question)

    def test_the_manuals_words_are_searched_too(self):
        self.own("clinic.txt", b"My baby was born at the clinic, and my baby was the one everybody there wanted to hold.", title="A story")
        self.own("aid.txt", b"Clear an obstructed airway with abdominal thrusts, or with chest thrusts for a person who is large.",
                 title="First aid")
        self.index.sync()
        self.assertEqual(self.titles("My baby is choking")[0], "First aid")

    def test_water_to_drink_is_not_answered_with_cleaning(self):
        clean = (b"6 tbsp bleach to 1-gallon water. Bleach is a strong and effective disinfectant and purifier, used for a gallon of "
                 b"safe water with bleach, and in water purification for drinking.")
        self.own("clean.txt", clean, title="Cleaning")
        drink = (b"Treating water with household bleach: for one gallon of water, surface water too, add a quarter teaspoon "
                 b"and let it stand. Any other disinfectant or a soak in it is for cleaning floors.")
        self.own("drink.txt", drink, title="Water")
        self.index.sync()
        self.assertEqual(self.titles("How much bleach makes a gallon of water safe to drink?"), ["Water", "Cleaning"])

    def test_a_combination_comes_after_the_medicine_alone(self):
        self.own("both.txt", b"Amoxicillin+clavulanic acid dose: amoxicillin component dose 500 mg every 8 hours, dose by mouth.",
                 title="Both")
        self.own("one.txt", b"Amoxicillin by mouth is given three times a day for a week, and the dose depends on the person.", title="One")
        self.index.sync()
        self.assertEqual(self.titles("amoxicillin dose"), ["One", "Both"])
        self.assertEqual(set(self.titles("amoxicillin+clavulanic acid dose")), {"One", "Both"})

    def test_nothing_is_read_twice(self):
        self.own("beans.txt", BEANS.encode())
        self.index.sync()
        with mock.patch.object(index, "cut", side_effect=AssertionError("read again")):
            self.index.sync()

    def test_a_library_that_does_not_answer_loses_nothing(self):
        self.box.shelf = {"a.txt": ("Boiling water at home", BOIL.encode())}
        self.index.sync()
        self.box.broken = True
        self.assertFalse(self.index.sync())
        self.assertEqual(self.titles("boiling water"), ["Boiling water at home"])

    def test_a_document_outside_the_files_folder_is_not_read(self):
        with open(os.path.join(self.dir, "secret.txt"), "w", encoding="utf-8") as f:
            f.write(BOIL)
        os.symlink(os.path.join(self.dir, "secret.txt"), os.path.join(self.dir, "files", "link.txt"))
        self.box.files = [{"path": p, "format": "txt", "stamp": "1", "title": "x"}
                          for p in ("files/../secret.txt", "files/link.txt", "secret.txt")]
        self.index.sync()
        self.assertEqual(self.titles("boiling water"), [])

    def test_a_damaged_index_is_made_again(self):
        with open(self.index.path, "wb") as f:
            f.write(b"this is not a database, not at all" * 200)
        self.own("beans.txt", BEANS.encode())
        self.index.sync()
        self.assertEqual(self.titles("pressure canner beans"), ["beans.txt"])

    def test_damage_anywhere_in_the_index_is_repaired(self):
        self.own("beans.txt", BEANS.encode())
        self.index.sync()
        size = os.path.getsize(self.index.path)
        with open(self.index.path, "r+b") as f:
            f.seek(4096)
            f.write(b"\xff" * (size - 4096))
        looks = iter([False, True])
        with mock.patch.object(self.index.stop, "wait", side_effect=lambda _: None if next(looks) is False else self.index.stop.set()):
            self.index.run()
        self.assertEqual((self.titles("pressure canner beans"), self.index.problem), (["beans.txt"], ""))

    def test_a_broken_document_does_not_stop_the_ones_after_it(self):
        with zipfile.ZipFile(os.path.join(self.dir, "x.epub"), "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("one.xhtml", "<p>" + BOIL * 20 + "</p>")
        with open(os.path.join(self.dir, "x.epub"), "rb") as f:
            data = bytearray(f.read())
        data[45:75] = b"\xff" * 30
        self.own("a.epub", bytes(data), title="Broken")
        self.box.shelf = {"s.txt": ("Odd \ud800 title", BOIL.encode())}
        self.own("z.txt", BEANS.encode())
        self.index.sync()
        self.assertEqual(self.titles("pressure canner beans"), ["z.txt"])
        self.assertEqual(self.titles("boiling water altitude"), ["Odd ? title"])
        self.assertEqual([u["title"] for u in self.index.summary()["unread"]], ["Broken"])

    def test_a_library_that_goes_away_midway_costs_nothing(self):
        self.box.shelf = {"a.txt": ("Boiling water at home", BOIL.encode())}
        self.index.sync()
        self.box.shelf = {"a.txt": ("A better name for it", BOIL.encode()), "b.txt": ("Beans in a jar", BEANS.encode())}
        self.box.away = True
        self.assertFalse(self.index.sync())                         # so it looks again soon
        self.assertEqual(self.titles("boiling water"), ["Boiling water at home"])
        self.assertEqual(self.index.summary()["unread"], [])
        self.box.away = False
        self.assertTrue(self.index.sync())
        self.assertEqual((self.titles("boiling water"), self.titles("pressure canner")), (["A better name for it"], ["Beans in a jar"]))

    def test_documents_that_always_fail_do_not_hold_up_the_rest(self):
        self.box.shelf = {f"bad{n}.txt": (f"Always fails {n}", None) for n in range(4)}
        self.box.shelf["good.txt"] = ("Boiling water at home", BOIL.encode())
        for _ in range(3):
            self.index.sync()
        self.assertEqual(self.titles("boiling water"), ["Boiling water at home"])
        for _ in range(12):
            self.index.sync()
        self.assertEqual(self.index.summary()["unreadable"], 4)
        self.assertTrue(self.index.sync())                          # listed, and left alone for some hours
        with sqlite3.connect(self.index.path) as db:                # and after those hours, not every half minute for ever
            db.execute("UPDATE documents SET tried = 0")
        db.close()
        self.index.resting.clear()
        self.assertIn(True, [self.index.sync() for _ in range(12)])

    def test_damage_only_a_search_meets_is_repaired(self):
        self.own("beans.txt", BEANS.encode())
        self.index.sync()
        with sqlite3.connect(self.index.path) as db:
            db.execute("DELETE FROM passages_data WHERE id > 10")
        db.close()
        self.assertEqual((self.titles("pressure canner beans"), self.index.problem), ([], "DatabaseError"))
        with mock.patch.object(self.index.stop, "wait", side_effect=lambda _: self.index.stop.set()):
            self.index.run()
        self.assertEqual(self.titles("pressure canner beans"), ["beans.txt"])

    def test_nothing_is_read_when_the_drive_is_nearly_full(self):
        self.own("beans.txt", BEANS.encode())
        with mock.patch.object(index, "KEEP_FREE", 1 << 62), self.assertRaises(index.Full):
            self.index.sync()

    def test_a_search_that_fails_is_said(self):
        self.own("beans.txt", BEANS.encode())
        self.index.sync()
        with sqlite3.connect(self.index.path) as db:
            db.execute("DROP TABLE documents")
        db.close()
        self.assertEqual(self.index.search("pressure canner beans"), [])
        self.assertEqual(self.index.summary()["problem"], "OperationalError")

    def test_questions_are_never_read_as_search_syntax(self):
        self.own("beans.txt", BEANS.encode())
        self.index.sync()
        for question in ('beans" OR title:x', "beans AND (", "NEAR(beans", "beans*", '"', "", "the of and"):
            self.index.search(question)
            self.assertEqual(self.index.problem, "", question)

    def test_no_index_is_no_passages(self):
        off = index.Index("", "http://127.0.0.1:1")
        self.assertEqual((off.search("beans"), off.summary()["documents"]), ([], 0))


class CutTest(unittest.TestCase):
    def test_lines_are_joined_and_odd_spaces_cleaned(self):
        self.assertEqual(index.paragraphs("Purify the wa-\nter now.\n\n Process\ufffdtime\u00a0here\n"),
                         ["Purify the water now.", "Process time here"])

    def test_contents_pages_and_figures_are_not_passages(self):
        self.assertTrue(index.prose(BOIL))
        self.assertFalse(index.prose("Boiling water ........ 12 Filters for water ........ 14 Storing water at home ........ 19"))
        self.assertFalse(index.prose("12 14 18 22 31 44 51 60 72 81 water 90 95 99"))

    def test_a_heading_starts_a_new_passage(self):
        page = ("4-78. Treat scorpion stings as you would a black widow bite, and watch the person for a day afterwards.\n\n"
                "SNAKEBITES\n\n4-79. The chance of a snakebite in a survival situation is rather small, if you know the snakes.\n")
        parts = index.sections(page)
        self.assertEqual([p.split()[0] for p in parts], ["4-78.", "SNAKEBITES"])
        self.assertEqual("".join(parts).split(), page.split())
        self.assertEqual(len(index.sections("FIRST AID\nCHAPTER SIX\n" + page)), 2)
        self.assertEqual(index.sections(""), [])
        for end in ("WARNING\nDo not elevate it.", "THE LEG\nDo not elevate it.", "DO NOT MAKE THE PERSON VOMIT\n" + BOIL):
            self.assertEqual(len(index.sections(BEANS + "\n\n" + end)), 1, end)
        started = time.monotonic()
        index.sections(("A" + " " * 40000 + "\n") * 3 + " " * 40000)
        self.assertLess(time.monotonic() - started, 1)

    def test_a_document_is_cut_at_its_headings(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt") as f:
            f.write(BEANS + "\n\nBOILING WATER\n\n" + BOIL)
            f.flush()
            found, _ = index.cut(f.name, "txt")
        self.assertEqual([text.split()[0] for _, text in found], ["Process", "BOILING"])

    def test_a_table_of_doses_is_a_passage(self):
        self.assertTrue(index.prose("Pints 20 min 11 lb 12 lb 13 lb 14 lb Quarts 25 min 11 lb 12 lb"))
        self.assertTrue(index.prose("Spare key is under the blue pot"))


class BothSearchesTest(unittest.TestCase):
    """What the index found and what Kiwix found, together."""

    def find(self, question, more, others=0, **options):
        crowd = [("Beans", f"/content/b/{n}",
                  [f"Green beans and a pressure canner, process number {'x' * (n + 1)}. " + "Beans are good food. " * 6])
                 for n in range(others)]
        with mock.patch.object(retrieve, "Library") as library, mock.patch.object(retrieve, "named_articles", return_value=crowd):
            library.return_value.search.return_value = []
            return retrieve.find_passages("http://x", question, more=more, **options)

    def passage(self, text, page):
        return {"title": "Guide", "text": text, "page": page, "link": f"/x#page={page}", "lead": False}

    def test_the_best_of_the_index_always_has_a_place(self):
        question = "How long do I process green beans in a pressure canner?"
        plain = self.passage("Snap beans in a pressure canner: process pints and quarts as follows, whatever the variety, "
                             + "at any altitude " * 30, 9)
        for figures in (False, True):
            kept = self.find(question, [plain], others=6, keep=3, figures=figures)
            self.assertEqual(len(kept), 3)
            self.assertIn(plain, kept)
        self.assertIs(kept[0], plain)                       # to be read by a person: the index's best first

    def test_what_only_shares_a_word_has_no_place(self):
        water = self.passage(BOIL, 1)
        guitar = [self.passage(f"A long guitar solo, number {'y' * n}, that nobody asked for and that never ends.", 10 + n)
                  for n in range(1, 6)]
        self.assertEqual(self.find("How long must water boil?", [water, *guitar], keep=8, figures=True), [water])


class CombinationTest(unittest.TestCase):
    def test_a_combination_is_not_the_medicine(self):
        both = {"title": "", "text": "Amoxicillin+clavulanic acid Oral: 80 mg/kg/day (amoxicillin component), 50 mg/kg of amoxicillin/dose"}
        self.assertTrue(index.only_combined(both, ["amoxicillin", "dose"]))
        self.assertFalse(index.only_combined({"title": "", "text": both["text"] + " Amoxicillin Oral: 80 mg/kg/day"}, ["amoxicillin"]))
        self.assertFalse(index.only_combined({"title": "", "text": "500 mg of amoxicillin, three times a day"}, ["amoxicillin"]))


if __name__ == "__main__":
    unittest.main()
