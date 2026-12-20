"""Conversations with the Ask page, kept on the box so they can be picked up from any device.

One file per conversation in a folder only the Ask service can write. There are no
passwords on the box, so anyone on its network can read and delete them: the page says so.
Standard library only.
"""
import json
import os
import re
import secrets
import threading
import time

FOLDER = os.environ.get("ASK_CONVERSATIONS", "/var/lib/faredge-ask/conversations")
MAX_CONVERSATIONS = 200       # beyond this, those answered least recently are deleted (by file time)
MAX_STORED_TURNS = 200        # a longer conversation keeps going, but only its last turns are stored
MAX_ANSWER_CHARS = 6000
LISTED = 50                   # how many of the most recent the page lists
CONVERSATION_ID = re.compile(r"[0-9a-f]{20}")
# One lock for every read-modify-write, so a turn is never lost between two devices and a
# deleted conversation is not written back by an answer that was still being written.
LOCK = threading.RLock()


def _path(cid):
    if not isinstance(cid, str) or not CONVERSATION_ID.fullmatch(cid):
        raise KeyError(cid)
    return os.path.join(FOLDER, cid + ".json")


def _now():
    return time.strftime("%Y-%m-%d %H:%M")


def new():
    """A new, empty conversation (not written until its first answer)."""
    return {"id": secrets.token_hex(10), "title": "", "created": _now(), "turns": [], "stored": False}


def load(cid):
    """The conversation with this id, or KeyError. A damaged file is treated as missing."""
    try:
        with open(_path(cid), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as err:
        raise KeyError(cid) from err
    if not isinstance(data, dict) or not isinstance(data.get("turns"), list):
        raise KeyError(cid)
    data.update(id=cid, stored=True)        # the file's name is the id, whatever the file says
    return data


def _save(conversation):
    """Written to a new file and moved into place, so a reader never sees half of one.
    Raises OSError if it cannot be written (a full drive, for example); nothing is left behind."""
    path = _path(conversation["id"])
    body = {k: v for k, v in conversation.items() if k != "stored"}
    body["turns"] = body["turns"][-MAX_STORED_TURNS:]
    os.makedirs(FOLDER, mode=0o700, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.new"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(body, f)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    _prune()


def add_turn(conversation, turn):
    """Records one question and its answer, and names the conversation after its first question.

    The stored copy is re-read first, so a turn added from another device in the meantime is
    kept. Returns False, writing nothing, if the conversation was deleted while it was being
    answered. Raises OSError if it cannot be written.
    """
    turn = dict(turn, a=str(turn.get("a", ""))[:MAX_ANSWER_CHARS], at=_now())
    with LOCK:
        try:
            current = load(conversation["id"])
        except KeyError:
            if conversation.get("stored"):
                return False                    # deleted while the answer was being written
            current = dict(conversation, turns=[])
        current["turns"].append(turn)
        if not current.get("title"):
            current["title"] = str(turn.get("q", ""))[:120]
        _save(current)
        conversation.update(current, stored=True)
    return True


def delete(cid):
    with LOCK:
        try:
            os.remove(_path(cid))
        except FileNotFoundError as err:
            raise KeyError(cid) from err


def listing(limit=LISTED):
    """The most recently used conversations: id, title, when last used, and how many turns.
    Only the files listed are read."""
    rows = []
    for name, mtime in _by_age()[::-1][:limit]:
        try:
            data = load(name[:-5])
        except KeyError:
            continue
        rows.append({"id": data["id"], "title": data.get("title", ""), "turns": len(data["turns"]),
                     "updated": time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime))})
    return rows


def _by_age():
    """(file name, modified time), oldest first. Files that vanish while being looked at are skipped."""
    found = []
    try:
        names = os.listdir(FOLDER)
    except OSError:
        return found
    for name in names:
        if name.endswith(".json") and CONVERSATION_ID.fullmatch(name[:-5]):
            try:
                found.append((name, os.path.getmtime(os.path.join(FOLDER, name))))
            except OSError:
                continue
    return sorted(found, key=lambda f: f[1])


def _prune():
    for name, _ in _by_age()[:-MAX_CONVERSATIONS]:
        try:
            os.remove(os.path.join(FOLDER, name))
        except OSError:
            pass
    # Leftovers of writes cut short (a power cut between writing and moving into place).
    try:
        for name in os.listdir(FOLDER):
            if name.endswith(".new") and time.time() - os.path.getmtime(os.path.join(FOLDER, name)) > 3600:
                os.remove(os.path.join(FOLDER, name))
    except OSError:
        pass
