"""Find passages in the box's own library that may answer a question.

Kiwix's full-text search picks candidate articles; articles named in the
question are fetched directly; each page is reduced to plain text, cut into
passages, and the passages are ranked against the question. If the best
passage shares too few of the question's words, nothing is returned.
Standard library only.
"""
import math
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser

STOP = set("a an and are as at be but by can do does for from how i in is it its me my of on or that the their there this to was "
           "what when where which who whom why will with you your did were has have had not no if so than then them they he she "
           "his her we us our about into over under after before most more many much some any".split())
SKIP_TAGS = {"script", "style", "table", "sup", "nav", "footer", "figure", "figcaption", "math", "noscript"}
BLOCK_TAGS = {"p", "li", "h1", "h2", "h3", "h4", "dd", "dt", "blockquote", "div", "section", "br", "tr"}
NOT_CONTENT = re.compile(r"^(Category|User|Template|Portal|File|Help|Wikipedia|Draft|Module|Talk|List of|Index of|Outline of|"
                         r"Highest Voted|Newest|Questions tagged)\b[: ']", re.I)
# Sections of an encyclopedia article that are lists of pointers, not content.
END_SECTIONS = re.compile(r"^(references|notes|external links|see also|further reading|bibliography|citations|sources|footnotes)\b", re.I)
MAX_PASSAGE_WORDS = 180
MAX_REQUESTS = 60          # per question, across searches and article fetches
MAX_PROBES = 400           # per question, looking for an article by name in each collection: counted apart, so that
                           # a box with many collections still has its searches left when the looking is done.
                           # Beyond it the less specific names are not looked up; the search covers every collection.
PROBES_AT_ONCE = 6


class LibraryUnavailable(Exception):
    """The library server could not be reached. This is not the same as "the library has nothing"."""


def words(text):
    """Key words of a text: lower case, no stop words; single characters only when they are digits."""
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and (len(w) > 1 or w.isdigit())]


class _Text(HTMLParser):
    """HTML to paragraphs of plain text, dropping tables, navigation and reference sections."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.buf, self.skip, self.in_end_section = [], [], 0, False

    def _text(self):
        return re.sub(r"\s+", " ", "".join(self.buf)).strip()

    def _flush(self):
        text = self._text()
        self.buf = []
        if text and not self.in_end_section:
            self.out.append(text)

    def handle_starttag(self, tag, attrs):
        if tag in ("h1", "h2"):
            self.skip = 0                 # an unclosed table or note must not swallow the rest of the page
        if tag in SKIP_TAGS:
            self.skip += 1
        if tag in BLOCK_TAGS:
            self._flush()

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS and self.skip:
            self.skip -= 1
        if tag in BLOCK_TAGS:
            if tag == "h2":
                # A "References" section is skipped; the next ordinary section is read again.
                self.in_end_section = bool(END_SECTIONS.match(self._text()))
            self._flush()

    def handle_data(self, data):
        if not self.skip:
            self.buf.append(data)


def html_to_paragraphs(html):
    parser = _Text()
    parser.feed(html)
    parser._flush()
    paragraphs = [p for p in parser.out if len(p) > 2]
    # Pages often open with the title two or three times (heading, then the lead sentence's subject).
    first = 0
    while first + 1 < len(paragraphs) and paragraphs[first] == paragraphs[first + 1]:
        first += 1
    return paragraphs[first:]


class Library:
    """One question's worth of requests to the library server, with a budget."""

    def __init__(self, base, timeout=15):
        self.base, self.timeout, self._books = base.rstrip("/"), timeout, None
        self.requests, self.probes, self._count = 0, 0, threading.Lock()

    def get(self, path, probe=False):
        """Text of a page. Returns None when the page does not exist. Raises LibraryUnavailable when the server cannot be reached."""
        with self._count:
            if not path.startswith("/") or (self.probes >= MAX_PROBES if probe else self.requests >= MAX_REQUESTS):
                return None
            if probe:
                self.probes += 1
            else:
                self.requests += 1
        try:
            with urllib.request.urlopen(self.base + path, timeout=self.timeout) as r:   # noqa: S310 - the box's own library server
                return r.read().decode("utf-8", "replace")
        except ValueError as err:                      # a path that is not a path on this server
            raise LibraryUnavailable(str(err)) from err
        except urllib.error.HTTPError as err:
            if err.code in (400, 404):
                return None
            raise LibraryUnavailable(f"the library server answered {err.code}") from err
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as err:
            raise LibraryUnavailable(str(err)) from err

    def books(self):
        """Paths of the collections on the box, e.g. /content/wikipedia_en_all_maxi_2026-09."""
        if self._books is None:
            catalog = self.get("/catalog/v2/entries?count=-1")
            if catalog is None:
                raise LibraryUnavailable("the library server has no catalogue at this address")
            self._books = list(dict.fromkeys(re.findall(r'<link type="text/html" href="(/content/[^"]+)"', catalog)))
        return self._books

    def search(self, query, limit=3):
        """Titles and links of the articles Kiwix ranks best for the query, across all collections."""
        xml = self.get(f"/search?{urllib.parse.urlencode({'pattern': query, 'format': 'xml', 'pageLength': limit})}")
        if not xml:
            return []
        try:
            root = ET.fromstring(xml)   # noqa: S314 - XML from the box's own kiwix-serve
        except ET.ParseError:
            return []
        hits = []
        for item in root.iter("item"):
            title, link = (item.findtext("title") or "").strip(), (item.findtext("link") or "").strip()
            # Index pages (categories, user pages, templates) list things; they do not explain them.
            if link and not NOT_CONTENT.match(title):
                hits.append((title, link))
        return hits


def capitalised_names(question):
    """Runs of capitalised words, e.g. "Ray Charles". The first word of the question counts only as part of a longer run."""
    runs = [m.group(0) for m in re.finditer(r"[A-Z][\w'-]+(?:\s+[A-Z][\w'-]+)*", question)]
    return [re.sub(r"\s+", " ", r) for r in runs if not (question.startswith(r) and " " not in r)]


def search_phrases(question):
    """Search phrases to try, most specific first. Kiwix's search wants every word of a phrase
    to match, so a long phrase often finds nothing: shorter ones follow as fallbacks."""
    key = words(question)
    longest = sorted(dict.fromkeys(key), key=len, reverse=True)
    pairs = [f"{a} {b}" for a, b in zip(key, key[1:])]          # neighbouring words, e.g. "reef knot"
    phrases = [" ".join(key[:8])] + capitalised_names(question) + [" ".join(longest[:3])] + pairs[:4]
    phrases += [" ".join(longest[:2])] + longest[:2]
    return [p for p in dict.fromkeys(phrases) if p]


def named_articles(library, question, limit=2):
    """Articles whose title is literally in the question ("Ray Charles", "reef knot"), fetched by name.
    Search ranks pages that mention a name above the page about it surprisingly often."""
    key = words(question)
    pairs = [f"{a} {b}" for a, b in zip(key, key[1:])][:3]
    single = sorted(dict.fromkeys(key), key=len, reverse=True)[:2]
    found = []
    with ThreadPoolExecutor(PROBES_AT_ONCE) as pool:
        for name in dict.fromkeys(capitalised_names(question) + pairs + single):
            title = name[:1].upper() + name[1:]
            links = [f"{book}/{urllib.parse.quote(title.replace(' ', '_'))}" for book in library.books()]
            # The first collection in the box's own order that has it, whichever answers first.
            pages = pool.map(lambda link: library.get(link, probe=True), links)
            hit = next(((link, html) for link, html in zip(links, pages) if html), None)
            pages.close()                             # what has not been asked for yet is not needed any more
            if hit:
                found.append((title, hit[0], html_to_paragraphs(hit[1])))
            if len(found) >= limit:
                break
    return found


def passages(paragraphs, target_words=110):
    """Group paragraphs into passages of roughly target_words words, never more than MAX_PASSAGE_WORDS."""
    out, cur, n = [], [], 0

    def close():
        nonlocal cur, n
        if cur:
            out.append(" ".join(cur))
        cur, n = [], 0

    def add(piece):
        nonlocal n
        piece = piece.strip()
        if not piece:
            return
        size = len(piece.split())
        if n and n + size > MAX_PASSAGE_WORDS:
            close()
        cur.append(piece)
        n += size
        if n >= target_words:
            close()

    for p in paragraphs:
        tokens = p.split()
        if len(tokens) <= target_words * 2:
            add(p)
            continue
        sentences = re.split(r"(?<=[.!?])\s+", p)
        if max(len(s.split()) for s in sentences) > MAX_PASSAGE_WORDS:     # no usable sentence breaks: cut by length
            sentences = [" ".join(tokens[i:i + target_words]) for i in range(0, len(tokens), target_words)]
        for sentence in sentences:
            add(sentence)
    close()
    return out


def stem(word):
    """Boil, boils, boiled and boiling are one word."""
    return re.sub(r"(?:ing|ed|es|s|e)$", "", word) if len(word) > 4 else word.removesuffix("s") if len(word) == 4 else word


def matched(question, passage):
    """How many of the question's key words appear in one passage (with its title), and how many there are."""
    key = {stem(w) for w in words(question)}
    return len(key & {stem(w) for w in words(passage["title"] + " " + passage["text"])}), len(key)


def coverage(question, passage):
    """Share of the question's key words that appear in one passage (with its title)."""
    hit, total = matched(question, passage)
    return hit / total if total else 0.0


def relevant(question, passage, min_coverage=0.5, enough=4):
    """Does the passage share enough of the question's words to be about the same thing?
    Half of them, or four for a long question, whose extra words are mostly padding."""
    hit, total = matched(question, passage)
    return total > 0 and (hit / total >= min_coverage or hit >= enough)


def rank(question, candidates, keep=3, per_article=2):
    """BM25 over the candidate passages. Returns the best few, at most per_article from one article,
    leaving out passages that score far below the best one."""
    q = set(words(question))
    if not q or not candidates:
        return []
    docs = [words(c["title"] + " " + c["text"]) for c in candidates]
    avg = sum(len(d) for d in docs) / len(docs) or 1
    df = {t: sum(1 for d in docs if t in d) for t in q}
    scored = []
    for c, d in zip(candidates, docs):
        score = 0.0
        for t in q:
            f = d.count(t)
            if f:
                idf = math.log(1 + (len(docs) - df[t] + 0.5) / (df[t] + 0.5))
                score += idf * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * len(d) / avg))
        # The opening paragraph of an article whose whole title is in the question says what the thing is.
        title = set(words(c["title"]))
        c["about"] = bool(score and title and title <= q and c.get("lead"))
        scored.append((score, c))
    scored.sort(key=lambda x: -x[0])
    if not scored or scored[0][0] <= 0:
        return []
    top, kept, per, seen_text = scored[0][0], [], {}, set()
    # One slot always goes to the opening paragraph of an article the question names: it says what
    # the thing is (and, for a person, when they lived). The other slots go purely by score.
    opening = next((c for score, c in scored if c["about"]), None)
    if opening:
        kept.append(opening)
        seen_text.add(" ".join(words(opening["text"])[:40]))
        per[" ".join(words(opening["title"]))] = 1
    for score, c in scored:
        fingerprint = " ".join(words(c["text"])[:40])
        name = " ".join(words(c["title"]))
        if score < top * 0.35 or fingerprint in seen_text or per.get(name, 0) >= per_article:
            continue
        seen_text.add(fingerprint)
        per[name] = per.get(name, 0) + 1
        kept.append(c)
        if len(kept) >= keep:
            break
    return kept


def find_passages(base, question, keep=3, min_coverage=0.5, more=(), figures=False):
    """The best passages for a question, or [] when the library does not seem to cover it.
    more: passages found some other way (the box's own index, ask/index.py), ranked with the rest.
    figures: the passages are to be read by a person looking for an amount, so the index's best come first.
    Raises LibraryUnavailable when the library server cannot be reached."""
    library = Library(base)
    library.books()                                   # fails here, clearly, if the library is down
    seen, candidates = set(), []

    def add(title, link, paragraphs):
        if link in seen:
            return
        seen.add(link)
        for n, text in enumerate(passages(paragraphs)):
            candidates.append({"title": title, "link": link, "text": text, "lead": n == 0})

    for title, link, paragraphs in named_articles(library, question):
        add(title, link, paragraphs)
    for query in search_phrases(question):
        for title, link in library.search(query):
            if link in seen or len(seen) >= 10:
                continue
            html = library.get(link)
            if html:
                add(title, link, html_to_paragraphs(html))
    candidates += more
    kept = rank(question, candidates, keep=keep)
    # If even the best passage shares few of the question's words, it is about something else:
    # better to say the library does not cover it than to hand a small model unrelated text.
    if not kept or not any(relevant(question, p, min_coverage) for p in kept):
        return []
    # The index weighs words against everything it holds, which a handful of candidates cannot: best few
    # always get a place, in exchange for the weakest of the others.
    best = [p for p in more[:max(1, keep - 2)] if relevant(question, p, min_coverage)]
    missing = [p for p in best if p not in kept]
    while missing and len(kept) + len(missing) > keep:
        weakest = next((n for n in range(len(kept) - 1, 0, -1) if kept[n] not in best), None)
        if weakest is None:
            missing.pop()
        else:
            kept.pop(weakest)
    kept += missing
    return [p for p in best if p in kept] + [p for p in kept if p not in best] if figures else kept


if __name__ == "__main__":
    import sys
    for i, p in enumerate(find_passages(sys.argv[1], " ".join(sys.argv[2:])), 1):
        print(f"[{i}] {p['title']}  ({p['link']})\n    {p['text'][:420]}\n")
