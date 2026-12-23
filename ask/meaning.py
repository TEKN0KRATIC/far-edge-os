"""How close in meaning a passage is to a question, from a very small model (45 MB) on the box's own model server.

Shared words find candidates quickly, but also bring a manual of wound stitches to a question about a flat tyre.
Sixteen passages take about 2 seconds on a Raspberry Pi 5. Without the model, passages are ranked by their words alone.
It also tells questions about health from others, by examples of both (examples.py): people in trouble seldom use the words
that a list has. Standard library only.
"""
import contextlib
import http.client
import json
import os
import threading
import time
import urllib.request

import examples
import subjects

MODEL = os.environ.get("ASK_MEANING", "all-minilm")      # empty: words alone
CLOSE = 0.5              # the best passage is this near or nearer: it is about the question
LOOSE = 0.4              # below this it is about something else
ABOUT = 0.6              # this near, the page is worth showing even when the model finds no answer in it
SPREAD = 0.2             # how far behind the best one a passage may be
MOST_CHARS = 900         # the model reads about this much of each
HEALTH = 0.05            # this much nearer to a question about health than to any other: it is about health (for all-minilm)
EXAMPLES = []            # what the model makes of the examples, once it has read them
SUBJECT = 0.45           # this near to how people describe a subject: it is worth looking up
BESIDE = 0.06            # another subject this little behind the nearest is looked up as well
SUBJECTS = []            # what the model makes of the descriptions in subjects.py, and of the subjects' names
ASKED = {}               # and of the last few questions
KEPT = os.environ.get("ASK_VECTORS", "")                 # the file that keeps both over a restart; empty: they are read each time
SAME = 0.999             # a text read again by the same model comes out this near to what it was
LEARNING = threading.Lock()
NAMES = list(dict.fromkeys(name for name, _ in subjects.ALL))
PREVENTION = "suicide prevention"                        # the subject for somebody who may be about to end their life
UNWELL = examples.HEALTH + [said for name, said in subjects.ALL if name == PREVENTION]      # "I wrote a goodbye letter" is about health


def vectors(server, texts, timeout):
    """What the model makes of each text, or None when it cannot be used."""
    if not MODEL or not texts:
        return None
    body = json.dumps({"model": MODEL, "input": texts, "truncate": True, "keep_alive": os.environ.get("ASK_KEEP_LOADED", "30m") or "5m"})
    try:
        request = urllib.request.Request(server.rstrip("/") + "/api/embed", body.encode(), {"Content-Type": "application/json"})   # noqa: S310
        with urllib.request.urlopen(request, timeout=timeout) as reply:   # noqa: S310 - the configured model server
            made = json.load(reply)["embeddings"]
        return made if len(made) == len(texts) else None
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
        return None


def of_questions(server, questions, timeout):
    """The same for questions, which are looked at for several things in a row: the last few are remembered."""
    known = {q: ASKED.get(q) for q in questions}
    if new := [q for q, one in known.items() if one is None]:
        made = vectors(server, new, timeout)
        if made is None:
            return None
        if len(ASKED) > 50:
            ASKED.clear()
        known.update(zip(new, made, strict=True))
        ASKED.update(known)
    return [known[q] for q in questions]


def forget():
    """What was made of the examples, the descriptions and the last questions: another model goes by the same name now."""
    EXAMPLES.clear()
    SUBJECTS.clear()
    ASKED.clear()


def alike(one, other):
    return sum(a * b for a, b in zip(one, other, strict=True))


def kept(server, timeout):
    """What the model made of each text before the last restart, by text. Two of them are read again: when they come out
    differently, another model goes by the same name now, and nothing of it is used. None when the model does not answer."""
    try:
        with open(KEPT, encoding="utf-8") as f:
            made = json.load(f)
        texts = [next(iter(made)), next(reversed(made))]
        if len({len(one) for one in made.values()}) != 1 or not all(abs(alike(one, one) - 1) < 0.001 for one in made.values()):
            return {}                       # (each of them has the length 1, so a changed digit shows)
    except (OSError, ValueError, TypeError, AttributeError, ArithmeticError, StopIteration, RecursionError):
        return {}                           # none yet, or damaged
    now = vectors(server, texts, timeout)
    try:
        if now is None or all(alike(one, made[text]) > SAME for text, one in zip(texts, now, strict=True)):
            return now and made
    except (ValueError, TypeError):
        pass
    forget()                                # they may be the other model's, too
    return {}


def keep(made):
    """Stores it, so that a restarted box can tell at once. Without room on the drive it is read again after the next start."""
    wanted = {*examples.HEALTH, *examples.OTHER, *(said for _, said in subjects.ALL), *NAMES}
    try:
        with open(KEPT + ".new", "w", encoding="utf-8") as f:
            json.dump({text: [round(n, 6) for n in one] for text, one in made.items() if text in wanted}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(KEPT + ".new", KEPT)
    except OSError:
        with contextlib.suppress(OSError):
            os.remove(KEPT + ".new")        # half a file only takes room that is needed


def read(server, lines, few, timeout, busy=lambda: False):
    """What the model makes of each line, a few at a time and none while busy, or None when it does not answer. Lines it has
    read before a restart are not read again."""
    made = kept(server, timeout) if KEPT else {}
    if made is None:
        return None
    new = [line for line in lines if line not in made]
    for at in range(0, len(new), few):
        while busy():
            time.sleep(1)
        some = vectors(server, new[at:at + few], timeout)
        if some is None:
            if at and KEPT:
                keep(made)                  # what there is need not be read a second time
            return None
        made.update(zip(new[at:at + few], some, strict=True))
    if new and KEPT:
        keep(made)
    return [made[line] for line in lines]


def learn(server, timeout=120):
    """Reads the examples, once: about 15 seconds on a Raspberry Pi 5, and longer on a busy one. So never while somebody waits
    for an answer: the server does it in the background when it starts. True when done."""
    with LEARNING:
        if not EXAMPLES:
            EXAMPLES[:] = read(server, UNWELL + examples.OTHER, 16, timeout) or []
        return bool(EXAMPLES)


def learn_subjects(server, busy=lambda: False, timeout=120):
    """Reads the descriptions of subjects, once: some minutes on a busy Raspberry Pi 5. A few at a time, and none while somebody
    waits for an answer, so that no question is held up. True when done."""
    if not SUBJECTS:
        SUBJECTS[:] = read(server, [said for _, said in subjects.ALL] + NAMES, 4, timeout, busy) or []
    return bool(SUBJECTS)


def nearness(server, question, timeout):
    """{subject: how near the question is to it}, or None when that cannot be told: the descriptions are still to be read, or the
    model is not there or does not answer in time."""
    asked = of_questions(server, [question], timeout) if SUBJECTS else None
    if not asked:
        return None
    near = {}
    try:
        for name, made in zip([name for name, _ in subjects.ALL] + NAMES, SUBJECTS, strict=True):
            if subjects.fits(name, question):
                near[name] = max(near.get(name, 0), alike(asked[0], made))
    except (ValueError, TypeError):
        forget()
        return None
    return near


def subjects_for(server, question, timeout=10):
    """What the manuals may call the thing in the question, the likeliest first: up to two names. None (not []) when that
    cannot be told. Without the one for a life in danger, which is for the next function."""
    near = nearness(server, question, timeout)
    if near is None:
        return None
    near.pop(PREVENTION, None)
    best = sorted(near, key=lambda name: -near[name])
    best = [name for name in best[:2] if near[name] >= max(SUBJECT, near[best[0]] - BESIDE)]
    return sorted(best, key=lambda name: name not in subjects.ABOUT_ANIMALS)       # about as near: the animal is the patient


def life_in_danger(server, question, timeout=10):
    """Does it sound like somebody who may end their life, more than like anything else? "Dad is choking on his food" can, too: so
    this adds to what is shown, and takes no page away."""
    near = nearness(server, question, timeout) or {}
    ours = near.pop(PREVENTION, 0)
    return ours >= SUBJECT and ours >= max(near.values(), default=0)


def margins(server, questions, timeout=10):
    """For each question, how much nearer it is to an example about health than to any other, or None when that cannot be told:
    the examples are still to be read, or the model is not there or does not answer in time."""
    asked = of_questions(server, questions, timeout) if EXAMPLES else None
    try:
        return asked and [max(alike(one, e) for e in EXAMPLES[:len(UNWELL)])
                          - max(alike(one, e) for e in EXAMPLES[len(UNWELL):]) for one in asked]
    except (ValueError, TypeError):
        forget()                            # it has to read them itself
        return None


def about_health(server, questions):
    """Whether one of the questions is about somebody's health, going by the examples, or None when that cannot be told."""
    found = margins(server, questions)
    return None if found is None else any(margin > HEALTH for margin in found)


def scores(server, question, passages, timeout=20):
    """One number for each passage, 1 at most, or None when the model cannot be used."""
    if not passages:
        return None
    made = vectors(server, [question] + [f"{p['title']}. {p['text'][:MOST_CHARS]}" for p in passages], timeout)
    try:
        return [alike(made[0], one) for one in made[1:]] if made else None
    except (ValueError, TypeError):
        return None
