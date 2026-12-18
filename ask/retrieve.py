"""Find passages in the box's own library that may answer a question.

Kiwix's full-text search picks candidate articles; each is fetched from the
library server, reduced to plain text, cut into passages, and the passages are
ranked against the question. Standard library only.
"""
import math
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

STOP = set("a an and are as at be but by can do does for from how i in is it its me my of on or that the their there this to was "
           "what when where which who whom why will with you your did were has have had not no if so than then them they he she "
           "his her we us our about into over under after before most more many much some any".split())
SKIP_TAGS = {"script", "style", "table", "sup", "nav", "footer", "figure", "figcaption", "math", "noscript"}
BLOCK_TAGS = {"p", "li", "h1", "h2", "h3", "h4", "dd", "dt", "blockquote", "div", "section", "br", "tr"}
# Sections of an encyclopedia article that are lists of pointers, not content.
NOT_CONTENT = re.compile(r"^(Category|User|Template|Portal|File|Help|Wikipedia|Draft|Module|Talk|List of|Index of|Outline of)\b[: ]", re.I)
END_SECTIONS = re.compile(r"^(references|notes|external links|see also|further reading|bibliography|citations|sources|footnotes)$", re.I)


def words(text):
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) > 1]


class _Text(HTMLParser):
    """HTML to paragraphs of plain text, dropping tables, references and navigation."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.buf, self.skip, self.done = [], [], 0, False

    def _flush(self):
        text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        self.buf = []
        if text:
            self.out.append(text)

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self.skip += 1
        if tag in BLOCK_TAGS:
            self._flush()

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS and self.skip:
            self.skip -= 1
        if tag in BLOCK_TAGS:
            if tag in ("h2", "h3"):
                heading = re.sub(r"\s+", " ", "".join(self.buf)).strip()
                if END_SECTIONS.match(heading):
                    self.done = True
            self._flush()

    def handle_data(self, data):
        if not self.skip and not self.done:
            self.buf.append(data)


def html_to_paragraphs(html):
    parser = _Text()
    parser.feed(html)
    parser._flush()
    return [p for p in parser.out if len(p) > 2]


def get(url, timeout=20):
    with urllib.request.urlopen(url, timeout=timeout) as r:   # noqa: S310 - the box's own library server
        return r.read().decode("utf-8", "replace")


def search(base, query, limit=6):
    """Titles and links of the articles Kiwix ranks best for the query, across all collections."""
    url = f"{base}/search?{urllib.parse.urlencode({'pattern': query, 'format': 'xml', 'pageLength': limit})}"
    try:
        root = ET.fromstring(get(url))   # noqa: S314 - XML from the box's own kiwix-serve
    except Exception:
        return []
    hits = []
    for item in root.iter("item"):
        title, link = item.findtext("title") or "", item.findtext("link") or ""
        # Index pages (categories, user pages, templates) list things; they do not explain them.
        if link and not NOT_CONTENT.match(title.strip()):
            hits.append((title.strip(), link.strip()))
    return hits


def passages(paragraphs, target_words=110):
    """Group paragraphs into passages of roughly target_words words."""
    out, cur, n = [], [], 0

    def add(piece):
        nonlocal cur, n
        if not piece.strip():
            return
        cur.append(piece.strip())
        n += len(piece.split())
        if n >= target_words:
            out.append(" ".join(cur))
            cur, n = [], 0

    for p in paragraphs:
        if len(p.split()) > target_words * 2:         # a very long paragraph: cut by sentences
            for sentence in re.split(r"(?<=[.!?])\s+", p):
                add(sentence)
        else:
            add(p)
    if cur:
        out.append(" ".join(cur))
    return out


def rank(question, candidates, keep=4):
    """BM25 over the candidate passages. candidates: list of dicts with 'text' and 'title'."""
    q = words(question)
    if not q or not candidates:
        return candidates[:keep]
    docs = [words(c["title"] + " " + c["text"]) for c in candidates]
    avg = sum(len(d) for d in docs) / len(docs) or 1
    df = {t: sum(1 for d in docs if t in d) for t in set(q)}
    scored = []
    for c, d in zip(candidates, docs):
        score = 0.0
        for t in set(q):
            f = d.count(t)
            if f:
                idf = math.log(1 + (len(docs) - df[t] + 0.5) / (df[t] + 0.5))
                score += idf * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * len(d) / avg))
        # An article whose whole title is in the question is probably what the question is about.
        title = set(words(c["title"]))
        if title and title <= set(q):
            score *= 1.6
            if c.get("lead"):          # ...and its opening paragraph says what the thing is: always worth reading
                score = score * 2 + 5
        scored.append((score, c))
    scored.sort(key=lambda x: -x[0])
    return [c for s, c in scored[:keep] if s > 0]


def capitalised_names(question):
    """Runs of capitalised words after the first character, e.g. "Ray Charles"."""
    runs = re.findall(r"\b([A-Z][\w'-]+)((?:\s+[A-Z][\w'-]+)*)", question[1:])
    return [re.sub(r"\s+", " ", " ".join(m)).strip() for m in runs]


def books(base):
    """Paths of the collections on the box, e.g. /content/wikipedia_en_all_maxi_2026-09."""
    try:
        catalog = get(f"{base}/catalog/v2/entries?count=-1")
        return list(dict.fromkeys(re.findall(r'<link type="text/html" href="(/content/[^"]+)"', catalog)))
    except Exception:
        return []


def named_articles(base, question):
    """Articles whose title is literally in the question ("Ray Charles", "reef knot"), fetched by name.
    Search ranks pages that mention a name above the page about it surprisingly often."""
    key = words(question)
    names = capitalised_names(question)
    pairs = [f"{a} {b}" for a, b in zip(key, key[1:])]
    singles = sorted(dict.fromkeys(key), key=len, reverse=True)[:2]
    found = []
    for name in dict.fromkeys(names + pairs + singles):
        for book in books(base):
            for title in dict.fromkeys([name[:1].upper() + name[1:], name.title()]):
                link = f"{book}/{urllib.parse.quote(title.replace(' ', '_'))}"
                try:
                    found.append((title, link, html_to_paragraphs(get(base + link, timeout=8))))
                    break
                except Exception:   # noqa: S112 - no article by that name in this collection
                    continue
        if len(found) >= 3:
            break
    return found


def coverage(question, kept):
    """Share of the question's key words that appear somewhere in the kept passages."""
    key = set(words(question))
    if not key:
        return 0.0
    text = set(words(" ".join(p["title"] + " " + p["text"] for p in kept)))
    return len(key & text) / len(key)


def search_phrases(question):
    """Search phrases to try, most specific first. Kiwix's search wants every word of a phrase
    to match, so a long phrase often finds nothing: shorter ones follow as fallbacks."""
    key = words(question)
    names = capitalised_names(question)
    longest = sorted(dict.fromkeys(key), key=len, reverse=True)
    pairs = [f"{a} {b}" for a, b in zip(key, key[1:])]          # neighbouring words, e.g. "reef knot"
    phrases = [" ".join(key[:8])] + names + [" ".join(longest[:3])] + pairs[:5] + [" ".join(longest[:2])] + longest[:2]
    return [p for p in dict.fromkeys(phrases) if p]


def find_passages(base, question, queries=None, articles=3, keep=4, max_articles=12, min_coverage=0.45):
    """The best passages for a question. queries: search phrases to try (default: derived from the question)."""
    queries = queries or search_phrases(question)
    seen, candidates = set(), []
    for title, link, paragraphs in named_articles(base, question):
        seen.add(link)
        for n, text in enumerate(passages(paragraphs)):
            candidates.append({"title": title, "link": link, "text": text, "lead": n == 0})
    for query in queries:
        for title, link in search(base, query, limit=articles):
            if link in seen or len(seen) >= max_articles:
                continue
            seen.add(link)
            try:
                paragraphs = html_to_paragraphs(get(base + link))
            except Exception:   # noqa: S112 - one unreadable article must not stop the answer
                continue
            for n, text in enumerate(passages(paragraphs)):
                candidates.append({"title": title, "link": link, "text": text, "lead": n == 0})
    kept = rank(question, candidates, keep=keep)
    # Passages that share few of the question's words are about something else: better to say
    # the library does not cover it than to hand a small model a pile of unrelated text.
    return kept if coverage(question, kept) >= min_coverage else []


if __name__ == "__main__":
    import sys
    for i, p in enumerate(find_passages(sys.argv[1], " ".join(sys.argv[2:])), 1):
        print(f"[{i}] {p['title']}  ({p['link']})\n    {p['text'][:420]}\n")
