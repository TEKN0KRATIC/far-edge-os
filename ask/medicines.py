"""The pages of the medicines a question names, from NHS Medicines A to Z when it is on the box.

A dose is only safe to show whole and for the right medicine. So medicines are recognised by the names in the
collection's own list, never by part of a word; the dosing part of a page is shown complete, never its first few
passages; and the part about who must not take the medicine always comes before it.
"""
import html
import re
import urllib.parse

import retrieve
from subjects import ANIMAL, FARM, HURT_SOMEONE, LEG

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
                    r"can i take|fever|pain|headache|how (?:much|many|often)|"
                    r"(?:give|gives|giving|gave|given) (?:him|her|them|it|me|my|our|the|an?)|"
                    r"(?:should|can|could|may) (?:he|she|they|we) (?:have|take|use))\b", re.I)
# Kept, met or bred, and not in the lists of subjects.py, which also choose what is looked up. A dose for people is shown
# with the warning on top, because many of these words mean something else as well.
MORE_ANIMALS = re.compile(
    r"\b(?:tortoises?|turtles?|terrapins?|geckos?|lizards?|iguanas?|chameleons?|bearded dragons?|snakes?|frogs?|toads?|newts?|axolotls?|"
    r"mouse|mice|rats?|degus?|chinchillas?|hedgehogs?|squirrels?|rac+oons?|opossums?|skunks?|fox(?:es)?|badgers?|deer|fawns?|"
    r"alpacas?|llamas?|camels?|buffalo(?:es)?|bison|reindeer|yaks?|emus?|ostrich(?:es)?|quails?|pheasants?|pigeons?|doves?|peacocks?|"
    r"guinea fowls?|ducklings?|goslings?|birds?|canar(?:y|ies)|finch(?:es)?|cockatiels?|cockatoos?|parakeets?|macaws?|lovebirds?|"
    r"fish(?:es)?|goldfish|koi|carp|betta|shrimps?|monkeys?|"
    r"staff(?:y|ie|ies)|mastiffs?|rottweilers?|dobermann?s?|boxers?|greyhounds?|whippets?|lurchers?|hounds?|"
    r"alsatians?|malinois|shepherds?|heelers?|kelp(?:y|ies?)|corgis?|pugs?|shih ?tzus?|maltese|pomeranians?|pekin(?:g?ese)|"
    r"schnauzers?|great danes?|st\.? bernards?|newfoundlands?|akitas?|malamutes?|samoyeds?|dalmatians?|weimaraners?|vizslas?|"
    r"rott(?:ies?|y)|yorkies?|westies?|jack russells?|cockapoos?|labradoodles?|\w+doodles?|frenchies?|gsd|mutts?|"
    r"mongrels?|siamese|persians?|bengals?|ragdolls?|maine coons?|tabb(?:y|ies)|tomcats?|moggies?|"
    r"bullocks?|steers?|hogs?|boars?|shoats?|hoggets?|wethers?|thoroughbreds?|shetlands?)\b"
    r"(?!(?:['’]s)?[ -](?:bites?(?! (?:at|his|her|its|himself|herself|itself)\b)|"
    r"bit (?:me|us|my|our)|stings?|stung (?:me|us|my|our)|allergy|"
    r"oil|bones?|flu|bars?|pie|fracture|arm|pads?|ticks?|shorts|toed|in (?:my|his|her) throat)\b)", re.I)
# What it did to somebody, who is then the patient.
BY_IT = re.compile(r"\b(?:(?:bitten|stung|scratched) by|bites? from|allerg\w+ to) (?:(?:an?|the|some) )?(?:\w+ )?"
                   + MORE_ANIMALS.pattern, re.I)
# An illness of people with an animal in its name. Only what can hardly be said of an animal: without the word, the dose for
# people is shown. ("My cow's milk is clotted" is about the cow.)
NO_ANIMAL = re.compile(r"\b(?:chicken|monkey)[ -]?pox\b|\bgoose[ -]?(?:bumps?|pimples?|flesh)\b|"
                       r"\bcow(?:['’]?s)?['’]? milk (?:(?:protein )?(?:allergy|intoleran\w+)|formula)\b", re.I)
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
    if not LITHIUM.search(question) or re.search(r"\bbatter|(?<!blood )\bcells?\b|\bion\b", question, re.I):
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
# Asking about taking it all the same: by oneself, by somebody one knows, or together with something.
USING = re.compile(r"\b(?:i|i'm|im|i've|me|my|our|we|he|she|him|her|can|could|should|safe|tak(?:e|es|en|ing)|took|giv(?:e|es|en|ing)|"
                   r"mix\w*|combin\w*|together|with|dos(?:es?|age|ing)|overdos\w*|alcohol|drink\w*|wine|beer|vodka|whisk(?:e?y)|"
                   r"grapefruit|pregnan\w*|breast-?feed\w*|stomach|if (?:you|they))\b|"
                   r"\b(?:is|are|was) [\w-]+ and [\w-]+\s*(?:\?|$)", re.I)

# Who asks is not who takes it.
POLITE = re.compile(r"\b(?:(?:can|could|would|will) you (?:please )?(?:tell|explain)(?: (?:to )?(?:me|us))?|(?:may|can|could) i ask|"
                    r"(?:tell|explain to) (?:me|us)|i (?:want|would like|wanted|need) to know|i['’]d like to know|i wonder(?:ed)?|"
                    r"(?:do|does) (?:you|anyone) know)\b", re.I)


def as_a_subject(question):
    """Is it about the medicine as such, so that the pages on taking it need not lead?"""
    return bool(BACKGROUND.search(question)) and not USING.search(POLITE.sub(" ", question))


def words(cards):
    """The words that the medicines on these cards go by, brands and American names too."""
    called = re.findall(r"[^\W\d_]+", " ".join([c["title"].split(": ")[0] for c in cards] + list(ALSO) + list(ALSO.values())).lower())
    return {*called, *(word + "s" for word in called)}


def look_up(base, question):
    """Passages, whole sections each, for the medicines the question names. [] without the collection, or without a medicine."""
    library = retrieve.Library(base)
    book = next((b for b in library.books() if BOOK.search(b)), None)
    listing = library.get(f"{book}/{HOME}") if book else None
    if not listing:
        return []
    home, names, out, shown, whom = f"{book}/{HOME}", named_in(listing), [], set(), for_whom(question)
    asked_for = find_names(question, names)
    said = NO_ANIMAL.sub(" ", LEG.sub(" ", question))
    animal = ANIMAL.search(said)
    people = card("These doses are for people", home, "Do not give them to an animal: ibuprofen and paracetamol (acetaminophen, Tylenol) "
                  "can kill dogs and cats, even in small amounts. Ask a vet.")
    if animal and asked_for and not HURT_SOMEONE.search(said):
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
    if (animal or FARM.search(said) or MORE_ANIMALS.search(BY_IT.sub(" ", said))) and out:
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
