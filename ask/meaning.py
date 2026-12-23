"""How close in meaning a passage is to a question, from a very small model (45 MB) on the box's own model server.

Shared words find candidates quickly, but also bring a manual of wound stitches to a question about a flat tyre.
Sixteen passages take about 2 seconds on a Raspberry Pi 5. Without the model, passages are ranked by their words alone.
Standard library only.
"""
import http.client
import json
import os
import urllib.request

MODEL = os.environ.get("ASK_MEANING", "all-minilm")      # empty: words alone
CLOSE = 0.5              # the best passage is this near or nearer: it is about the question
LOOSE = 0.4              # below this it is about something else
ABOUT = 0.6              # this near, the page is worth showing even when the model finds no answer in it
SPREAD = 0.2             # how far behind the best one a passage may be
MOST_CHARS = 900         # the model reads about this much of each


def scores(server, question, passages, timeout=20):
    """One number for each passage, 1 at most, or None when the model cannot be used."""
    if not MODEL or not passages:
        return None
    texts = [question] + [f"{p['title']}. {p['text'][:MOST_CHARS]}" for p in passages]
    body = json.dumps({"model": MODEL, "input": texts, "truncate": True, "keep_alive": os.environ.get("ASK_KEEP_LOADED", "30m") or "5m"})
    try:
        request = urllib.request.Request(server.rstrip("/") + "/api/embed", body.encode(), {"Content-Type": "application/json"})   # noqa: S310
        with urllib.request.urlopen(request, timeout=timeout) as reply:   # noqa: S310 - the configured model server
            asked, *rest = json.load(reply)["embeddings"]
        if len(rest) != len(passages):
            return None
        return [sum(a * b for a, b in zip(asked, one, strict=True)) for one in rest]
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
        return None
