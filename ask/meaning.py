"""How close in meaning a passage is to a question, from a very small model (45 MB) on the box's own model server.

Shared words find candidates quickly, but also bring a manual of wound stitches to a question about a flat tyre.
Sixteen passages take about 2 seconds on a Raspberry Pi 5. Without the model, passages are ranked by their words alone.
It also tells questions about health from others, by examples of both (examples.py): people in trouble seldom use the words
that a list has. Standard library only.
"""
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
LEARNING = threading.Lock()
NAMES = list(dict.fromkeys(name for name, _ in subjects.ALL))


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


def alike(one, other):
    return sum(a * b for a, b in zip(one, other, strict=True))


def learn(server, timeout=120):
    """Reads the examples, once: about 15 seconds on a Raspberry Pi 5, and longer on a busy one. So never while somebody waits
    for an answer: the server does it in the background when it starts. True when done."""
    with LEARNING:
        if not EXAMPLES:
            lines, made = examples.HEALTH + examples.OTHER, []
            for at in range(0, len(lines), 16):
                some = vectors(server, lines[at:at + 16], timeout)
                if some is None:
                    return False
                made += some
            EXAMPLES[:] = made
        return True


def learn_subjects(server, busy=lambda: False, timeout=120):
    """Reads the descriptions of subjects, once: some minutes on a busy Raspberry Pi 5. A few at a time, and none while somebody
    waits for an answer, so that no question is held up. True when done."""
    lines, made = [said for _, said in subjects.ALL] + NAMES, []
    if len(SUBJECTS) == len(lines):
        return True
    for at in range(0, len(lines), 4):
        while busy():
            time.sleep(1)
        some = vectors(server, lines[at:at + 4], timeout)
        if some is None:
            return False
        made += some
    SUBJECTS[:] = made
    return True


def subjects_for(server, question, timeout=10):
    """What the manuals may call the thing in the question, the likeliest first: up to two names. None (not []) when that
    cannot be told: the descriptions are still to be read, or the model is not there or does not answer in time."""
    asked = vectors(server, [question], timeout) if SUBJECTS else None
    if not asked:
        return None
    near = {}
    try:
        for name, made in zip([name for name, _ in subjects.ALL] + NAMES, SUBJECTS, strict=True):
            if subjects.fits(name, question):
                near[name] = max(near.get(name, 0), alike(asked[0], made))
    except (ValueError, TypeError):
        SUBJECTS.clear()                    # another model under the same name, as in margins
        return None
    best = sorted(near, key=lambda name: -near[name])
    best = [name for name in best[:2] if near[name] >= max(SUBJECT, near[best[0]] - BESIDE)]
    return sorted(best, key=lambda name: name not in subjects.ABOUT_ANIMALS)       # about as near: the animal is the patient


def margins(server, questions, timeout=10):
    """For each question, how much nearer it is to an example about health than to any other, or None when that cannot be told:
    the examples are still to be read, or the model is not there or does not answer in time."""
    asked = vectors(server, questions, timeout) if EXAMPLES else None
    try:
        return asked and [max(alike(one, e) for e in EXAMPLES[:len(examples.HEALTH)])
                          - max(alike(one, e) for e in EXAMPLES[len(examples.HEALTH):]) for one in asked]
    except (ValueError, TypeError):
        EXAMPLES.clear()                    # another model under the same name: it has to read them itself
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
