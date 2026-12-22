"""The pages of the medicines a question names, from NHS Medicines A to Z when it is on the box.

A dose is only safe to show whole and for the right medicine. So medicines are recognised by the names in the
collection's own list, never by part of a word; the dosing part of a page is shown complete, never its first few
passages; and the part about who must not take the medicine always comes before it.
"""
import html
import re
import urllib.parse

import retrieve

BOOK = re.compile(r"/content/nhs[^/]*medicines[^/]*$", re.I)
HOME = "www.nhs.uk/medicines/"
MOST_MEDICINES = 4
# Names the list does not have: American ones, brands, and older spellings. Only where the medicine is the same everywhere
# (Benadryl, for one, is not) and comes in the same strengths (Aleve does not).
ALSO = {"acetaminophen": "paracetamol", "tylenol": "paracetamol", "panadol": "paracetamol", "advil": "ibuprofen", "motrin": "ibuprofen",
        "albuterol": "salbutamol", "ventolin": "salbutamol", "claritin": "loratadine", "zyrtec": "cetirizine",
        "allegra": "fexofenadine", "augmentin": "co amoxiclav", "amoxicillin clavulanate": "co amoxiclav", "amox clav": "co amoxiclav",
        "amoxicillin clavulanic acid": "co amoxiclav", "amoxicillin and clavulanic acid": "co amoxiclav",
        "amoxicillin with clavulanic acid": "co amoxiclav", "amoxicillin and clavulanate": "co amoxiclav", "amoxiclav": "co amoxiclav",
        "coamoxiclav": "co amoxiclav", "cocodamol": "co codamol", "paracetamol and codeine": "co codamol",
        "codeine and paracetamol": "co codamol", "tylenol with codeine": "co codamol", "codeine and ibuprofen": "ibuprofen and codeine",
        "ibuprofen with codeine": "ibuprofen and codeine", "paracetamol with codeine": "co codamol",
        "nurofen plus": "ibuprofen and codeine", "ibuprofen codeine": "ibuprofen and codeine", "codeine ibuprofen": "ibuprofen and codeine",
        "paracetamol codeine": "co codamol", "codeine paracetamol": "co codamol", "acetaminophen codeine": "co codamol",
        "acetaminophen and codeine": "co codamol", "acetaminophen with codeine": "co codamol",
        "tylenol codeine": "co codamol", "tylenol and codeine": "co codamol",
        "amoxycillin": "amoxicillin", "amoxil": "amoxicillin", "asprin": "aspirin", "codine": "codeine", "amoxicilin": "amoxicillin",
        "tylonol": "paracetamol", "paracetemol": "paracetamol", "cephalexin": "cefalexin",
        "keflex": "cefalexin", "cipro": "ciprofloxacin", "flagyl": "metronidazole", "zithromax": "azithromycin",
        "valium": "diazepam", "prilosec": "omeprazole", "lasix": "furosemide", "ferrous sulphate": "ferrous sulfate"}
# What follows a medicine's name in the list when it has a page for each form, or for each age.
FORM = re.compile(r" (?:for|tablets?|inhalers?|injections?|nasal|eye|skin|buccal|rectal|capsules?|liquid)\b.*$")
# Products that hold more, or something else, than the medicine whose name they carry; and combinations without a page.
OTHER_PRODUCT = re.compile(
    r"\btylenol (?:number |no )?(?:[34]|iii|iv)\b(?! (?:times|x|or|to \d|hours?|days?|weeks?|months?|years?|yrs?|y|yo|mo)\b)"
    r"|\btylenol (?:8 ?h(?:ou)?rs?|arthritis|650(?: ?mg)?|er|extended)\b|\bpanadol extra\b"
    r"|\b(?:tylenol|panadol|advil|motrin|nurofen|sudafed|calpol|claritin|allegra|zyrtec) (?:extra strength )?"
    r"(?:pm|night\w*|day(?:time)?(?! \d)|pe|d|plus|dual|advance|"
    r"congestion|nasal|sinus|allergy (?:and )?(?:sinus|relief|congestion)|"
    r"(?:cold|flu)(?! (?:sores?|compress|packs?)\b))(?: (?:and )?(?:flu|sinus))?\b"
    r"|\b(?:aspirin|paracetamol|acetaminophen|ibuprofen) (?:pm|plus|(?:cold|flu) and \w+)\b"
    r"|\b(?:dayquil|nyquil|excedrin|theraflu|lemsip|alka seltzer|night nurse|day nurse)\b"
    r"|\b(?:trimethoprim (?:and )?sulfameth\w+|sulfameth\w+ (?:and )?trimethoprim|bactrim|septra|septrin|co trimoxazole|cotrimoxazole)\b")
BEAST = (r"(?:dogs?|dogg(?:y|ies|os?)|cats?|pups?|pupp(?:y|ies)|kitt(?:y|ies|ens?)|horses?|pony|ponies|donkeys?|goats?|cows?|"
         r"calf|calves|cattle|sheep|lambs?|pigs?|chickens?|hens?|ducks?|rabbits?|bunn(?:y|ies)|ferrets?|hamsters?|gerbils?|guinea pigs?|"
         r"parrots?|pets?|livestock|"
         r"labradors?|retrievers?|terriers?|poodles?|spaniels?|beagles?|bulldogs?|german shepherds?|chihuahuas?|husk(?:y|ies)|collies?|"
         r"dachshunds?|pit ?bulls?)")
ANIMAL = re.compile(rf"\b{BEAST}\b", re.I)
# The animal is the patient, unless it hurt someone or someone is allergic to it. A calf can be part of a leg.
HURT_SOMEONE = re.compile(rf"\b{BEAST} (?:has |just )*(?:bit|bitten|scratched|kicked) (?:me|us|my|our|him|someone)\b|"
                          rf"\b(?:bitten|scratched|kicked|bites?|scratch(?:es)?) (?:by|from) (?:\w+ ){{0,2}}{BEAST}\b|"
                          rf"\b{BEAST} (?:bites?|scratch(?:es)?|allergy)\b|"
                          rf"\ballerg\w+ to (?:\w+ )?{BEAST}\b", re.I)
LEG = re.compile(r"\bcal(?:f|ves)\b(?= (?:muscles?|pain|strain|cramps?|injury))|"
                 r"\b(?:pulled|sore|strained|torn|my (?:left|right)) calf\b", re.I)
CHILD = re.compile(r"\b(?:child\w*|kids?|bab(?:y|ies)|infants?|toddlers?|newborns?|neonat\w*|(?:grand)?(?:sons?|daughters?)|boys?|girls?|"
                   r"teen\w*|youngsters?|little ones?|paediatric|pediatric|\d+[- ]?(?:days?|weeks?|months?|mo)[- ]olds?|"
                   r"(?:an?|my|our|aged) \d+[- ]?(?:weeks?|months?)(?! pregnant)|"
                   r"(?:he|she)(?:'s| is) \d+ (?:weeks?|months?)(?! pregnant))\b", re.I)
ADULT = re.compile(r"\b(?:adults?|grown.?ups?|m[ae]n|wom[ae]n|husband|wife|elderly|pregnant)\b", re.I)
# "for 2 years" is how long, not how old.
AGE = re.compile(r"\b(?:aged?|age of|(?:he|she|who)(?:'s| is)) (\d{1,3})\b"
                 r"(?! ?(?:stone|st|kg|kilos?|lbs?|pounds|hours?|days?|weeks?|months?|f(?:oo|ee)?t|%))|"
                 r"\b(\d{1,3})[- ]?(?:y/?o\b|(?:years?|yrs?)[- ]olds?\b)"
                 r"|\b(?:an?|my|our) (\d{1,3})[- ]?(?:years?|yrs?)\b", re.I)
UNITS = ("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
         "seventeen eighteen nineteen").split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
NUMBER = re.compile(rf"\b(?:({'|'.join(TENS)})(?:[- ]({'|'.join(UNITS[:9])}))?|({'|'.join(UNITS)}))\b", re.I)
# A misspelt name counts only where the question is plainly about taking something.
TAKING = re.compile(r"\b(?:dos(?:es?|age|ing)|overdose|\d+ ?m[gl]|tablets?|pills?|capsules?|medicines?|medication|"
                    r"can i take|fever|pain|headache)\b", re.I)
# Names in the list that mean something else at least as often.
LITHIUM = re.compile(r"\b(?:dos(?:es?|age|ing)|tablets?|mg|carbonate|citrate|bipolar|mania|i take|taking)\b", re.I)
HOW = re.compile(r"how (?:and when )?to (?:take|give|use|have)\b|how (?:much|long)\b|dosage\b|changes to your dose|"
                 r"if (?:you|your child)\b.*\b(?:forget|miss|too much)\b", re.I)
WHO = re.compile(r"who (?:can|may|should)\b", re.I)
WITH = re.compile(r"(?:taking|giving|using|mixing)\b.*\bwith\b", re.I)
PARTS = (("who can and cannot take it", WHO, "who-can-and-cannot-"), ("how to take it", HOW, "how-and-when-to-"),
         ("with other medicines", WITH, "-with-other-medicines"))
STRENGTH = ("Amounts in ml are only right for the strength written beside them. This is a British page: the liquid sold elsewhere, "
            "and drops for infants above all, can be stronger. Compare the mg in each ml with the label on your bottle.")
NOT_THE_PAGE = re.compile(r"support links|related conditions|useful resources|find out more|more in |reporting side|related res", re.I)
# A box inside a section, whose title has the rank of a section's.
INSIDE = re.compile(r"(?:important|information|(?:non-)?urgent advice|immediate action)\b", re.I)


def plain(text):
    """Lower case, with everything that is not a letter or digit as one space."""
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def lines_of(fragment):
    """The text of a piece of HTML, a line for each paragraph and list item: amounts by age must not run together."""
    text = re.sub(r"<(script|style|svg|nav|footer|button)\b.*?</\1>|<!--.*?-->", " ", fragment, flags=re.S | re.I)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"<li\b[^>]*>", "\n- ", text, flags=re.I)
    text = re.sub(r"<h[1-6]\b[^>]*>", "\n\n", text, flags=re.I)
    text = re.sub(r"</?(?:p|div|h[1-6]|ul|ol|li|section|table|tr|br|details|summary|main|article)\b[^>]*>", "\n", text, flags=re.I)
    text = html.unescape(re.sub(r"<[^>]*>", "", text)).replace("\ufeff", "")
    text = re.sub(r"\n-\s+", "\n- ", text)              # an item that holds a paragraph starts on the next line
    out = []
    for line in (re.sub(r"\s+", " ", raw).strip() for raw in text.split("\n")):
        if line not in ("", "-") or (not line and out and out[-1]):
            out.append(line)
    return re.sub(r"\n+- ", "\n- ", "\n".join(out)).strip()


def sections(page):
    """(heading, HTML) of each section of a page, the heading included in the HTML."""
    main = re.search(r"<main\b.*?</main>", page, re.S | re.I)
    out = []
    for piece in re.split(r"(?=<h[12]\b)", main[0] if main else page, flags=re.I)[1:]:
        title = re.match(r"<h[12]\b.*?</h[12]>", piece, re.S | re.I)
        heading = lines_of(title[0]) if title else ""
        if out and INSIDE.match(heading):
            out[-1] = (out[-1][0], out[-1][1] + piece)
        else:
            out.append((heading, piece))
    return out


def named_in(listing):
    """{name: [(label, slug)]} from the collection's own list, a medicine with several pages under its bare name too."""
    names, labels = {}, {}
    for slug, inner in re.findall(r'<a\b[^>]*href="(?:\./)?([a-z0-9-]+/)"[^>]*>(.*?)</a>', listing, re.S):
        label = lines_of(inner)
        own = label.split(", see ")[-1]
        labels.setdefault(slug, own)
        called = {plain(re.sub(r"\(.*?\)", "", label.split(", see ")[0])), plain(re.sub(r"\(.*?\)", "", own)),
                  *(plain(b) for b in re.findall(r"\((.*?)\)", own) if " and " not in b)}
        for name in called | {FORM.sub("", name) for name in called}:
            if name and (own, slug) not in names.setdefault(name, []):
                names[name].append((own, slug))
    # A brand stands beside one age in the list (Nurofen: adults), and is sold for both.
    for name, pages in names.items():
        if len(pages) == 1 and not re.search(r" for (?:adults|children)$", name):
            slug = pages[0][1]
            for here, there in (("-for-adults/", "-for-children/"), ("-for-children/", "-for-adults/")):
                other = slug.removesuffix(here) + there
                if slug.endswith(here) and other in labels:
                    pages.append((labels[other], other))
    names.pop("prep", None)                            # far more often what is done before cooking
    return names


def find_names(question, names):
    """[(as asked, name)] of the medicines in the question in order, longest names first so a combination is not taken
    for its parts. The name is None for a product or combination that has no page of its own."""
    text, found = f" {plain(question)} ", []

    def take(start, end, name):
        nonlocal text
        found.append((start, text[start:end], name))
        text = text[:start] + "." * (end - start) + text[end:]

    known = {**{n: n for n in names}, **{a: n for a, n in ALSO.items() if n in names}}
    if not LITHIUM.search(question) or re.search(r"\bbatter|\bcells?\b|\bion\b", question, re.I):
        known.pop("lithium", None)
    several = sorted((n for n in known if " " in n), key=len, reverse=True)
    for asked in several + [None] + sorted((n for n in known if " " not in n), key=len, reverse=True):
        if asked is None:
            while other := OTHER_PRODUCT.search(text):
                take(*other.span(), None)
        elif len(asked) > 3:
            while at := re.search(rf"(?<= ){asked}s?(?= )", text):
                take(*at.span(), known[asked])
    # One slip of the pen in a long word; the page's title says which medicine it is.
    if TAKING.search(question) or CHILD.search(question):
        for word in [w for w in text.split() if len(w) > 7 and w.isalpha() and not w.endswith("ing")]:
            near = {known[n] for n in known if " " not in n and n[0] == word[0] and one_slip(word, n)}
            if len(near) == 1:
                at = text.index(f" {word} ") + 1
                take(at, at + len(word), near.pop())
    return list({name or asked: (asked, name) for _, asked, name in sorted(found, key=lambda f: f[0])}.values())


def one_slip(a, b):
    """Are the words one letter apart: one more, one less, another, or two swapped?"""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    n = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return a[n + 1:] == b[n + 1:] or a[n + 1:] == b[n:] or a[n:] == b[n + 1:] or (a[n:n + 2] == b[n:n + 2][::-1] and a[n + 2:] == b[n + 2:])


def in_digits(question):
    """The question with its numbers written in digits."""
    def digits(m):
        tens, unit, alone = (w and w.lower() for w in m.groups())
        if alone:
            return str(UNITS.index(alone) + 1)
        return str(20 + 10 * TENS.index(tens) + (UNITS.index(unit) + 1 if unit else 0))

    return NUMBER.sub(digits, question)


def about_a_child(question):
    return bool(CHILD.search(question) or CHILD.search(in_digits(question)))


def for_whom(question):
    """"child", "adult", or None when the question does not say, or says both (a grown-up son)."""
    text = in_digits(question)
    ages = [int(next(filter(None, m))) for m in AGE.findall(text)]
    if any(a < 18 for a in ages):
        return "child"
    if about_a_child(question):
        return None if ages else "child"
    return "adult" if ages or ADULT.search(text) else None


def of_the_form(question, name, pages):
    """The pages for the form the question names (tablets, inhaler, cream), or all of them when it names none."""
    words = {w.rstrip("s") for w in plain(question).split()}
    words |= {"skin"} & {"skin" for w in words if w in ("cream", "ointment", "lotion")}
    ordinary = {"for", "and", "adult", "children", *(w.rstrip("s") for w in name.split())}
    chosen = [p for p in pages if words & {w.rstrip("s") for w in plain(re.sub(r"\(.*?\)", "", p[0])).split()} - ordinary]
    return chosen or pages


# Asking about a medicine as a subject, not about taking it.
BACKGROUND = re.compile(r"\b(?:who (?:discovered|invented|made|first)|"
                        r"(?:was|were|when) \w* ?(?:discovered|invented)|(?:discovered|invented) by|"
                        r"the history of|made (?:from|of)|tell (?:me|us) about|germinat\w*|"
                        r"what (?:is|are|was) (?:an? )?[\w-]+(?: and [\w-]+)?\s*(?:\?|$)|what \w+ (?:is|are)\s*(?:\?|$)|what does \w+ mean|"
                        r"where does|patent\w*|chemical (?:formula|structure|name)|molecule)", re.I)


def look_up(base, question):
    """Passages, whole sections each, for the medicines the question names. [] without the collection, or without a medicine."""
    library = retrieve.Library(base)
    book = next((b for b in library.books() if BOOK.search(b)), None)
    listing = library.get(f"{book}/{HOME}") if book else None
    if not listing:
        return []
    home, names, out, shown, whom = f"{book}/{HOME}", named_in(listing), [], set(), for_whom(question)
    asked_for = find_names(question, names)
    animal = ANIMAL.search(LEG.sub(" ", question))
    people = card("These doses are for people", home, "Do not give them to an animal: ibuprofen and paracetamol (acetaminophen, Tylenol) "
                  "can kill dogs and cats, even in small amounts. Ask a vet.")
    if animal and asked_for and not HURT_SOMEONE.search(question):
        return [people]
    for asked, name in asked_for[:MOST_MEDICINES]:
        if name is None:
            out.append(card(f"{asked.capitalize()}: not in this guide", home, "This is a product or combination with other medicines in it "
                            "than the plain one, and the guide has no page for it. Do not go by the dose of the plain medicine: read "
                            "its own packet or leaflet."))
            continue
        pages, elsewhere = names[name], []
        ages = {a: [p for p in pages if f" for {e}" in p[0]] for a, e in (("adult", "adults"), ("child", "children"))}
        if not (ages["adult"] and ages["child"]):
            pages = of_the_form(question, name, pages)
        elif whom:
            pages, elsewhere = ages[whom], ages["adult" if whom == "child" else "child"]
        elif about_a_child(question):
            pages = ages["child"] + ages["adult"]
        if len(pages) > 2:
            out.append(card(f"{asked.capitalize()}: which form?", home, "The dose is different for each form. Ask again with the form you "
                            "have:\n" + "\n".join(f"- {label}" for label, _ in pages)))
            continue
        for label, slug in pages:
            if slug not in shown:
                shown.add(slug)
                out += page_cards(library, home + slug, label)
        out += [card(label, home + slug, "This is a separate page, with other doses. Open it if that is who you are asking about.")
                for label, slug in elsewhere if slug not in shown]
        shown |= {slug for _, slug in elsewhere}
    if animal and out:
        out.insert(0, people)                          # whoever the patient is, nobody can miss it
    if left := asked_for[MOST_MEDICINES:]:
        out.insert(0, card("Not everything you asked about is shown", home,
                           "Ask about these on their own: " + ", ".join(a for a, _ in left) + "."))
    return out


def card(title, link, text):
    return {"title": title, "link": link, "text": text, "lead": False}


def page_cards(library, link, label):
    """Who can and cannot take a medicine, how to take it, and what it must not be taken with, each complete."""
    page = library.get(link)
    if not page:
        return []
    out = []
    for part, wanted, where in PARTS:
        at, source, own = link, page, re.search(rf'href="([^"#?]*{where}[^"#?]*)"', page)
        if own:
            at = urllib.parse.urljoin(link, own[1])
            source = library.get(at) or ""
        chosen = [s for s in sections(source) if (not NOT_THE_PAGE.match(s[0]) if own else wanted.match(s[0]))]
        text = "\n\n".join(filter(None, (lines_of(s[1]) for s in chosen)))
        if not text:
            continue
        if part == "how to take it" and re.search(r"\d ?ml\b", text):
            text = f"{STRENGTH}\n\n{text}"
        reviewed = re.search(r"Page last reviewed:?\s*(?:<[^>]*>\s*)*([0-9]{1,2} \w+ [0-9]{4})", source)
        if reviewed and "Page last reviewed" not in text:
            text += f"\n\nPage last reviewed: {reviewed[1]}"
        out.append(card(f"{label}: {part}", at, text))
    if not any(c["title"].endswith(": how to take it") for c in out):
        out.append(card(label, link, "The library has a page about this, but no dose on it that can be shown here. Open the page, or ask "
                        "about one medicine or brand by its own name."))
    return out
