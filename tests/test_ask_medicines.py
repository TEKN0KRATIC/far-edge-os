"""Tests for the medicine pages (ask/medicines.py): a stand-in for NHS Medicines A to Z, no model."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ask"))
import medicines  # noqa: E402
import retrieve  # noqa: E402

BOOK = "/content/nhs.uk_en_medicines_2026-09"
LIST = {
    "amoxicillin": "Amoxicillin", "aspirin": "Aspirin", "co-amoxiclav": "Co-amoxiclav", "codeine": "Codeine", "insulin": "Insulin",
    "co-codamol-for-adults": "Co-codamol for adults", "co-codamol-for-children": "Co-codamol for children", "lithium": "Lithium",
    "hydrocortisone-for-skin": "Hydrocortisone for skin", "hydrocortisone-tablets": "Hydrocortisone tablets",
    "hydrocortisone-injections": "Hydrocortisone injections", "folic-acid": "Folic acid", "salbutamol-inhaler": "Salbutamol inhalers",
    "ibuprofen-and-codeine-nurofen-plus": "Ibuprofen and codeine", "ibuprofen-for-adults": "Ibuprofen for adults (Nurofen)",
    "ibuprofen-for-children": "Ibuprofen for children", "chlorphenamine-including-piriton": "Chlorphenamine (Piriton)",
    "paracetamol-for-adults": "Paracetamol for adults", "paracetamol-for-children": "Paracetamol for children (Calpol)"}
AGES = "".join(f"<li><p>{n} years, give {n}ml</p></li>" for n in range(1, 60))
SINGLE = f"""<nav>Skip to main content</nav><main><h1>X</h1><h2>What X is for</h2><p>Pain.</p>
<h2>How to take X</h2><p>By mouth, for a while.</p><h3>Liquid</h3><ul>{AGES}</ul><h2>Important</h2><p>No more than 3 doses a day.</p>
<h2>If you take too much X</h2><p>Call.</p><h2>Who can and cannot take X</h2><p>Do not give X to children.</p>
<h2>Taking X with other medicines</h2><p>Not with Y.</p>
<h2>Side effects of X</h2><p>Many.</p><p>Page last reviewed: 2 June 2025</p></main><footer>Crown copyright</footer>"""
PAGES = {slug: SINGLE for slug in LIST}
PAGES["amoxicillin"] = f"""<main><h1>Amoxicillin</h1><ul>
<li><a href="{BOOK}/www.nhs.uk/medicines/amoxicillin/how-and-when-to-take-amoxicillin/">How</a>
<li><a href="who-can-and-cannot-take-amoxicillin/">Who</a></ul></main>"""
PAGES["amoxicillin/how-and-when-to-take-amoxicillin"] = (
    "<main><h1>How and when</h1><p>250mg to 500mg.</p><h2>If you forget</h2><p>Wait.</p></main>")
PAGES["amoxicillin/who-can-and-cannot-take-amoxicillin"] = "<main><h1>Who can</h1><p>Not with a penicillin allergy.</p></main>"
PAGES["insulin"] = "<main><h1>Insulin</h1><h2>Types of insulin</h2><p>Five.</p></main><footer>Crown copyright</footer>"


def get(library, path, probe=False):
    if path.startswith("/catalog/"):
        return "".join(f'<link type="text/html" href="{b}"/>' for b in ("/content/other", BOOK))
    slug = path.removeprefix(f"{BOOK}/{medicines.HOME}").strip("/")
    if not slug:
        return "".join(f'<li><a class="x" href="{s}/">{label}</a></li>' for s, label in LIST.items()) + (
            '<a href="paracetamol-for-children/">Calpol, see Paracetamol for children (Calpol)</a><a href="./#a">A</a>')
    return PAGES.get(slug)


@mock.patch.object(retrieve.Library, "get", get)
class MedicinesTest(unittest.TestCase):
    def titles(self, question):
        return [c["title"] for c in medicines.look_up("http://x", question)]

    def about(self, question):
        return list(dict.fromkeys(t.split(":")[0] for t in self.titles(question)))

    def test_a_section_is_shown_whole_with_each_amount_on_its_line(self):
        who, how, mixed = medicines.look_up("http://x", "aspirin dose")
        self.assertEqual([c["title"] for c in (who, how, mixed)], [
            "Aspirin: who can and cannot take it", "Aspirin: how to take it", "Aspirin: with other medicines"])
        self.assertIn("Not with Y.", mixed["text"])
        self.assertTrue(how["text"].startswith(medicines.STRENGTH))      # the page has amounts in ml
        self.assertIn("Call.", how["text"])                              # what to do about too much
        for n in range(1, 60):
            self.assertIn(f"\n- {n} years, give {n}ml\n", how["text"])
        self.assertIn("No more than 3 doses a day.", how["text"])       # a box in the section belongs to it
        self.assertTrue(how["text"].endswith("Page last reviewed: 2 June 2025"))
        for other in ("Many.", "Pain.", "copyright", "Do not give"):
            self.assertNotIn(other, how["text"])
        self.assertIn("Do not give X to children.", who["text"])

    def test_pages_of_their_own_are_followed(self):
        who, how = medicines.look_up("http://x", "What is the dose of amoxicillin?")
        self.assertIn("penicillin allergy", who["text"])
        self.assertEqual(how["text"], "How and when\n\n250mg to 500mg.\n\nIf you forget\n\nWait.")
        self.assertTrue(how["link"].endswith("/how-and-when-to-take-amoxicillin/"))

    def test_every_medicine_is_found_by_its_own_name_and_only_that(self):
        for label in LIST.values():
            with self.subTest(label):
                found = self.about(f"What is the dose of {label}?")
                self.assertEqual(found[0], label)
                self.assertTrue(len(found) == 1 or "(" in label, found)     # the brand is sold for the other age too

    def test_other_names(self):
        for asked, label in {"Calpol": "Paracetamol for children (Calpol)", "Nurofen": "Ibuprofen for children",
                             "Augmentin": "Co-amoxiclav",
                             "amoxicillin-clavulanate": "Co-amoxiclav", "Ventolin": "Salbutamol inhalers", "aspirins": "Aspirin",
                             "piriton": "Chlorphenamine (Piriton)", "ibuprofen with codeine": "Ibuprofen and codeine",
                             "codeine and ibuprofen": "Ibuprofen and codeine", "paracetamol/codeine": "Co-codamol for children",
                             "amoxicilin": "Amoxicillin"}.items():
            with self.subTest(asked):
                self.assertEqual(self.about(f"{asked} dose for a child")[0], label)

    def test_child_adult_or_both(self):
        child, adult = "Ibuprofen for children", "Ibuprofen for adults (Nurofen)"
        for who, wanted in {"my 6yo": child, "a 4 yr old": child, "a girl aged 7": child, "a 3 month old": child, "my grandson": child,
                            "my little one": child, "a teenager": child, "a six year old": child, "my six-year-old": child,
                            "a four month old, I am a mum": child, "the mother of a newborn": child, "a 40 year old": adult,
                            "a twenty five year old": adult, "my husband": adult}.items():
            with self.subTest(who):
                self.assertEqual(self.about(f"ibuprofen dose for {who}")[0], wanted)
                # The other page is named, without its doses.
                last = medicines.look_up("http://x", f"nurofen dose for {who}")[-1]
                self.assertEqual({last["title"], wanted}, {child, adult})
                self.assertNotIn("ml", last["text"])
        for both in ("I'm a 30 year old mum, ibuprofen dose for my baby", "I am aged 40, what ibuprofen dose for my child",
                     "ibuprofen dose, she is 8 weeks"):
            with self.subTest(both):
                self.assertTrue(self.titles(both)[0].startswith(child + ":"))
        for named in ("ibuprofen (Nurofen) dose for a child", "how much ibuprofen like Nurofen for my 3 year old"):
            with self.subTest(named):
                self.assertTrue(self.titles(named)[0].startswith(child + ":"))
        for who in ("someone who is 16 stone", "someone of 20 kg", "a headache I have had for 2 years", "a week"):
            with self.subTest(who):
                self.assertEqual(self.about(f"ibuprofen dose for {who}"), [adult, child])

    def test_who_must_not_take_it_is_always_first(self):
        for question in ("aspirin dose", "How much aspirin for my 10yo?", "aspirin for someone of 20 kg", "ibuprofen dose"):
            with self.subTest(question):
                self.assertIn("who can and cannot", self.titles(question)[0])

    def test_each_medicine_that_is_named(self):
        self.assertEqual(self.about("How much aspirin and codeine together?"), ["Aspirin", "Codeine"])
        self.assertEqual(self.about("amoxicilin and aspirin dose"), ["Amoxicillin", "Aspirin"])
        five = medicines.look_up("http://x", "dose of aspirin, codeine, amoxicillin, folic acid and lithium")
        self.assertIn("lithium", five[0]["text"])                        # what is left out is said, first

    def test_a_product_with_more_in_it_is_not_the_plain_medicine(self):
        for asked in ("Tylenol PM", "Tylenol 3", "Tylenol #3 how much", "Tylenol number 3", "Tylenol 8 hour",
                      "Tylenol 650mg", "Tylenol extra strength PM",
                      "Tylenol Arthritis", "NyQuil",
                      "Advil Cold and Sinus", "Sudafed PE", "trimethoprim-sulfamethoxazole"):
            with self.subTest(asked):
                only, = medicines.look_up("http://x", f"{asked} dose")
                self.assertIn("not in this guide", only["title"])
        for plain in ("Tylenol 3 times a day", "Tylenol extra strength dose",
                      "paracetamol day 2 of fever", "paracetamol extra dose by mistake"):
            with self.subTest(plain):
                self.assertIn("Paracetamol for adults", self.about(plain))

    def test_many_forms_are_asked_about_and_no_dose_is_said_so(self):
        form, = medicines.look_up("http://x", "hydrocortisone dose")
        self.assertIn("- Hydrocortisone tablets", form["text"])
        self.assertNotIn("give", form["text"])
        self.assertEqual(self.about("hydrocortisone tablet dose"), ["Hydrocortisone tablets"])
        self.assertEqual(self.about("hydrocortisone cream dose"), ["Hydrocortisone for skin"])
        insulin, = medicines.look_up("http://x", "insulin dose")
        self.assertIn("no dose on it that can be shown here", insulin["text"])

    def test_what_is_not_about_a_medicine_for_people(self):
        for question in ("How long does a lithium battery last?", "How much bleach in a gallon of water?", "dose",
                         "What charge current does a lithium cell take?", "How much for an aspiring actor?"):
            with self.subTest(question):
                self.assertEqual(self.titles(question), [])
        for question in ("a dog bit my son, aspirin dose", "a cat scratched me, aspirin dose", "aspirin dose for a pulled calf muscle"):
            with self.subTest(question):
                self.assertIn("Aspirin", self.about(question))

    def test_no_dose_for_an_animal(self):
        for question in ("tell me the aspirin dose for my dog", "my dog is sore, how much ibuprofen",
                         "my dog has a pulled muscle, aspirin dose",
                         "ibuprofen dose for my fur baby cat", "my cat has an allergy, how much piriton", "aspirin for my dog with a bite",
                         "how much ibuprofen for my kitty",
                         "aspirin for my labrador",
                         # the animal did something to itself, to another one or to a thing: it is still the patient
                         "my cat scratched her ear raw, how much ibuprofen can i give",
                         "my dog bit his tongue, how much aspirin can i give him",
                         "my dog fell on his leg, how much ibuprofen can he have", "my dog trod on the glass, can i give him ibuprofen",
                         "my dog attacked the medicine cupboard and ate ibuprofen", "my dog threw her dinner up, can she have aspirin",
                         "my dog crushed the box and ate the ibuprofen", "my horse rolled on his back and seems sore, how much aspirin",
                         "my pig crushed her piglet, can i give her ibuprofen"):
            with self.subTest(question):
                self.assertEqual(self.titles(question), ["These doses are for people"])
        for question in ("a dog bit my son, aspirin dose", "my dog was bitten by another dog, how much ibuprofen"):
            with self.subTest(question):
                self.assertEqual(self.titles(question)[0], "These doses are for people")

    def test_a_warning_for_a_farm_animal(self):
        for question in ("how much ibuprofen for my mare", "aspirin dose for a ewe", "a bull kicked me, how much ibuprofen"):
            with self.subTest(question):
                titles = self.titles(question)
                self.assertEqual(titles[0], "These doses are for people")
                self.assertGreater(len(titles), 1)                               # such a word can mean something else: the dose stays

    def test_a_warning_for_other_animals(self):
        for question in ("can I give my tortoise ibuprofen", "how much ibuprofen can i give a mouse", "aspirin for our alpaca",
                         "amoxicillin for my koi", "my staffy ate ibuprofen", "ibuprofen for my gecko", "ibuprofen for my siamese",
                         "aspirin for a hedgehog", "my goldendoodle is sore, aspirin dose"):
            with self.subTest(question):
                titles = self.titles(question)
                self.assertEqual(titles[0], "These doses are for people")
                self.assertGreater(len(titles), 1)

    def test_an_animal_in_the_words_only(self):
        for question in ("paracetamol for chicken pox", "how much ibuprofen with chicken pox",
                         "goose bumps and a fever, how much paracetamol",
                         "aspirin after a rat bite", "a snake bit me, aspirin dose", "aspirin for hives", "aspirin and fish oil",
                         "a frog in my throat, codeine dose", "my labs are back, aspirin dose",
                         "my boxer shorts rub, hydrocortisone for skin",
                         "cow's milk allergy, amoxicillin dose", "chicken-pox, how much ibuprofen", "aspirin for a boxer's fracture",
                         "I ate shepherd's pie, can I take ibuprofen", "aspirin dose for bird flu", "ibuprofen after a snake-bite",
                         "my son fell off the monkey bars, how much ibuprofen", "I was bitten by a rat, can I take amoxicillin",
                         "I am allergic to fish, can I take ibuprofen", "aspirin after being bitten by a big snake"):
            with self.subTest(question):
                titles = self.titles(question)
                self.assertNotIn("These doses are for people", titles)
                self.assertGreater(len(titles), 1)

    def test_the_animal_is_still_the_patient(self):
        for question in ("my cat ate chicken soup, how much aspirin", "my dog has chicken pox, aspirin dose",
                         "can I give aspirin for a dog walking with a limp?", "my old dog walking stiffly, can I give her ibuprofen",
                         "my horse riding lame, can I give him ibuprofen", "the dressing came off my dog, can I give him ibuprofen",
                         "the bandage fell off my cat, how much aspirin", "she fell off the cat tree, can I give her ibuprofen",
                         "my cow's milk has dried up, can I give her aspirin", "my cows milk is clotted, how much amoxicillin",
                         "how much aspirin for my cows milk fever", "can I give my dog meat with ibuprofen in it",
                         "the hair of the dog falls out, aspirin dose", "as a dog owner, can I give him ibuprofen",
                         "I'm the pet sitter and he has a fever, how much aspirin can I give him"):
            with self.subTest(question):
                self.assertEqual(self.titles(question), ["These doses are for people"])
        for question in ("my whippet scratched her leg, can I give her ibuprofen", "my greyhound bit her tongue, ibuprofen dose",
                         "my rat bites his tail, aspirin dose"):
            with self.subTest(question):
                self.assertEqual(self.titles(question)[0], "These doses are for people")

    def test_a_slip_of_the_pen(self):
        for question in ("give her ibuprofin", "how much ibuprofin", "should he have amoxicilinn", "how many asprins"):
            with self.subTest(question):
                self.assertGreater(len(self.titles(question)), 1)
        for question in ("how many stations are there", "how much does an aspiring actor earn", "is ibuprofin a word"):
            with self.subTest(question):
                self.assertEqual(self.titles(question), [])
        self.assertIn("Lithium", self.about("lithium tablets and my blood cell count"))

    def test_as_a_subject_or_taking_it(self):
        for question in ("What is warfarin?", "who discovered aspirin", "Could you tell me about codeine?",
                         "may I ask what warfarin is", "I want to know who discovered aspirin",
                         "tell me about aspirin", "where does codeine come from"):
            with self.subTest(question):
                self.assertTrue(medicines.as_a_subject(question))
        for question in ("what is codeine and alcohol?", "what is paracetamol and wine?", "tell me about mixing ibuprofen and aspirin",
                         "tell me about aspirin for my mum", "what is codeine and can I take it?", "how much codeine",
                         "tell me about taking codeine with alcohol", "can you tell me about codeine in pregnancy",
                         "what is warfarin and aspirin?", "tell me about ibuprofen on an empty stomach",
                         "tell me about aspirin if you have asthma"):
            with self.subTest(question):
                self.assertFalse(medicines.as_a_subject(question))

    def test_background_is_not_about_taking_it(self):
        for question in ("Who discovered morphine?", "What is aspirin made from?", "What is warfarin?", "When was penicillin discovered?",
                         "may I ask what warfarin is",
                         "Could you tell me about codeine?"):
            with self.subTest(question):
                self.assertTrue(medicines.BACKGROUND.search(question))
        for question in ("is 8 co-codamol too many", "I took too many co-codamol", "is it ok to take codeine with alcohol",
                         "when is my next codeine due", "What is the most codeine in a day?", "tylenol #3", "can grandma take naproxen",
                         "my daughter has a history of asthma, can she take ibuprofen", "I discovered I took two aspirin twice",
                         "ibuprofen for a chemical burn?"):
            with self.subTest(question):
                self.assertFalse(medicines.BACKGROUND.search(question))


class WithMedicinesTest(unittest.TestCase):
    def test_the_rest_of_the_answer(self):
        import server
        other = {"title": "Book", "link": "/files/data/a.pdf#page=2", "text": "t"}
        piece = {"title": "Piece", "link": f"{BOOK}/www.nhs.uk/medicines/aspirin/", "text": "t"}
        whole = {"title": "Whole: how to take it", "link": piece["link"], "text": "all"}
        with mock.patch.object(medicines, "look_up", return_value=[whole]):
            self.assertEqual(server.with_medicines("q", [piece, other]), [whole, other])
        refused = {"title": "Not in this guide", "link": "/", "text": ""}
        with mock.patch.object(medicines, "look_up", return_value=[refused]):
            self.assertEqual(server.with_medicines("q", [piece, other]), [refused, piece, other])
        with mock.patch.object(medicines, "look_up", return_value=[]):
            self.assertEqual(server.with_medicines("q", [piece, other]), [piece, other])
        with mock.patch.object(medicines, "look_up", side_effect=retrieve.LibraryUnavailable("500")):
            self.assertEqual(server.with_medicines("q", [piece, other]), [piece, other])


if __name__ == "__main__":
    unittest.main()
