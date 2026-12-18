"""Tests for the parts of "ask the library" that need no library and no model."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ask"))
import answer   # noqa: E402
import retrieve   # noqa: E402

PAGE = """<html><body><nav>Menu</nav><h1>Reef knot</h1>
<p>The reef knot, or square knot, is a binding knot.<sup>[1]</sup></p>
<table><tr><td>ABOK #1204</td></tr></table>
<ul><li>Right over left</li><li>Left over right</li></ul>
<script>var x = 1;</script>
<h2>References</h2><p>Ashley, Clifford. The Ashley Book of Knots.</p></body></html>"""


class RetrieveTest(unittest.TestCase):
    def test_html_becomes_paragraphs_without_tables_scripts_or_references(self):
        paragraphs = retrieve.html_to_paragraphs(PAGE)
        text = " | ".join(paragraphs)
        self.assertIn("The reef knot, or square knot, is a binding knot.", text)
        self.assertIn("Right over left", text)
        for unwanted in ("ABOK", "var x", "Menu", "Ashley, Clifford", "[1]"):
            self.assertNotIn(unwanted, text)

    def test_passages_group_paragraphs_to_about_the_target_size(self):
        paragraphs = ["word " * 40] * 7
        out = retrieve.passages(paragraphs, target_words=110)
        self.assertEqual([len(p.split()) for p in out], [120, 120, 40])

    def test_a_very_long_paragraph_is_cut_at_sentences(self):
        out = retrieve.passages(["One two three four five. " * 60], target_words=50)
        self.assertGreater(len(out), 4)
        self.assertTrue(all(p.endswith(".") for p in out))

    def test_rank_prefers_the_passage_that_shares_the_question_words(self):
        candidates = [{"title": "Crochet", "text": "Crochet uses a hook and yarn to make fabric."},
                      {"title": "Bowline", "text": "The bowline forms a fixed loop at the end of a rope.", "lead": True},
                      {"title": "Sheet bend", "text": "The sheet bend joins two ropes."}]
        best = retrieve.rank("What is a bowline used for?", candidates, keep=1)
        self.assertEqual(best[0]["title"], "Bowline")

    def test_rank_drops_passages_that_share_nothing(self):
        self.assertEqual(retrieve.rank("How do I change a car tyre?", [{"title": "Crochet", "text": "Hook and yarn."}]), [])

    def test_search_phrases_include_names_and_word_pairs(self):
        phrases = retrieve.search_phrases("What is the mnemonic for tying a reef knot like Ray Charles?")
        self.assertIn("Ray Charles", phrases)
        self.assertIn("reef knot", phrases)
        self.assertEqual(len(phrases), len(set(phrases)))

    def test_index_pages_are_not_content(self):
        for title in ("Category:Water", "User Skupsum", "List of knots", "Template:Knots"):
            self.assertTrue(retrieve.NOT_CONTENT.match(title), title)
        for title in ("Bowline", "Userkare", "Categorical imperative", "Listening"):
            self.assertFalse(retrieve.NOT_CONTENT.match(title), title)

    def test_coverage_is_the_share_of_question_words_found(self):
        kept = [{"title": "Bowline", "text": "A fixed loop."}]
        self.assertEqual(retrieve.coverage("bowline loop tyre car", kept), 0.5)
        self.assertEqual(retrieve.coverage("the of and", kept), 0.0)


class AnswerTest(unittest.TestCase):
    def test_prompt_numbers_the_passages_and_ends_with_the_question(self):
        prompt = answer.build_prompt("Why?", [{"title": "A", "text": "one"}, {"title": "B", "text": "two"}])
        self.assertIn("[1] (A) one", prompt)
        self.assertIn("[2] (B) two", prompt)
        self.assertTrue(prompt.endswith("Question: Why?"))

    def test_cited_lists_passage_numbers(self):
        self.assertEqual(answer.cited("A fixed loop [2]. Easy to untie [1][2]."), [1, 2])

    def test_a_refusal_is_recognised_even_when_it_cites_passages(self):
        self.assertTrue(answer.declined(answer.NOT_COVERED))
        self.assertTrue(answer.declined("The provided passages do not mention snake bites. [1] is about waste."))
        self.assertTrue(answer.declined("There is no information about that."))

    def test_an_answer_is_not_a_refusal(self):
        self.assertFalse(answer.declined("The bowline forms a fixed loop [1]."))
        self.assertFalse(answer.declined("It is a stopper knot [1]. It does not jam as badly as the overhand [1]."))

    def test_a_refusal_sentence_added_after_a_cited_answer_is_removed(self):
        self.assertEqual(answer.clean("A fixed loop [1].  The library on this box does not cover that."), "A fixed loop [1].")
        self.assertEqual(answer.clean(answer.NOT_COVERED), answer.NOT_COVERED)

    def test_the_rules_are_one_fixed_block(self):
        self.assertIn(answer.NOT_COVERED, answer.RULES)
        self.assertNotIn("{", answer.RULES)


if __name__ == "__main__":
    unittest.main()
