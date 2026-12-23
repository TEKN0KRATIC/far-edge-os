#!/usr/bin/env python3
"""The "Ask" page: questions answered from the box's own library by a local language model.

Serves one page and a small API. An answer is streamed as it is written, with the
passages it was drawn from. One question is answered at a time: a small machine
cannot usefully run two. The others wait in line, and each is told its place. Standard library only.
"""
import contextlib
import http.client
import ipaddress
import json
import os
import re
import select
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import answer
import conversations
import index
import meaning
import medicines
import retrieve
import subjects

# Where to listen. Only this machine by default: the proxy in front is what the network reaches.
LISTEN_HOST, _, LISTEN_PORT = os.environ.get("ASK_LISTEN", "127.0.0.1:8083").rpartition(":")
LIBRARY = os.environ.get("ASK_LIBRARY", "http://127.0.0.1:8081")       # the box's own kiwix-serve
MODEL_SERVER = os.environ.get("ASK_SERVER", "http://127.0.0.1:11434")  # any Ollama-compatible server
DEFAULT_MODEL = os.environ.get("ASK_MODEL", "lfm3")
MAX_QUESTION = 300
MAX_BODY = 16384
ANSWER_SECONDS = 300          # the longest one answer may take before the box gives up on it


def setting(name, default, low, high):
    """A whole number from the environment, kept within bounds; the default if it is not a number."""
    try:
        return min(high, max(low, int(os.environ.get(name) or default)))
    except ValueError:
        return default


# Sized for a Raspberry Pi 5 with 8 GB. Measured on a stand-in limited to 4 cores and 8 GB
# (2026-12-20): going from 4,096 to 16,384 tokens of context adds about 0.3 GB with lfm3
# (1.4 to 1.7 GB in all), so memory is not the limit; time is, at roughly 10 to 14 tokens a
# second there and slower on a Pi. The same context is used for every call to the model, so
# the model server does not reload the model between the follow-up rewrite and the answer.
CONTEXT = setting("ASK_CONTEXT", 8192, 2048, 32768)              # tokens the model reads at once
ANSWER_TOKENS = min(setting("ASK_ANSWER_TOKENS", 400, 100, 1500), CONTEXT // 2)  # the longest answer (400 is about 300 words)
PASSAGES = setting("ASK_PASSAGES", 5, 1, 10)                     # passages from the library per question
RESERVED_TOKENS = 600         # the rules, the question and the reminder, with room to spare
# The names this box is reached by (see host_ok); passed in by the installer, comma-separated.
BOX_NAMES = {n.strip().lower() for n in os.environ.get("BOX_NAMES", "").split(",") if n.strip()}
PRIVATE_ENDINGS = (".local", ".lan", ".home.arpa", ".internal", ".localhost")


def host_ok(host):
    """The same rule as the console (admin/admin.py): answer only to the box's own names and
    addresses, so a website using DNS rebinding cannot read or add to stored conversations."""
    name = (host or "").strip().lower()
    if name.startswith("["):
        name = name[1:].split("]", 1)[0]
    elif name.count(":") == 1:
        name = name.rsplit(":", 1)[0]
    name = name.rstrip(".")
    if not name or len(name) > 253:
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    return "." not in name or name.endswith(PRIVATE_ENDINGS) or name in BOX_NAMES
READYING = threading.Lock()                 # one model being loaded ahead of a question
WANTED = []                                 # the model to load next: one or none
BUSY = threading.Lock()                     # one answer at a time
LINE = []                                   # the questions waiting for it, first come first served
LINE_CHANGED = threading.Condition()
LINE_LENGTH = 6                             # more people than this are asked to try again later
# What Kiwix cannot search: PDFs and people's own documents. Kept beside the conversations; empty turns it off.
DOCUMENTS = index.Index(os.environ.get("ASK_INDEX", ""), LIBRARY, os.environ.get("ASK_FILES", ""),
                        os.environ.get("ASK_FILES_DIR", ""), busy=lambda: BUSY.locked() or bool(LINE))
PULL = {"state": "idle", "detail": ""}      # progress of fetching the default model, shown on the page

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html"), encoding="utf-8") as _f:
    PAGE = _f.read()


def ensure_small_model():
    """The small model that sorts passages and tells questions about health from others. In the background, beside the download
    of the one that writes, which can take hours. Questions can be answered without it, only less well: so nothing on the page."""
    said = {}
    fetch_model(meaning.MODEL, said)
    if said["state"] == "failed":
        print("ask:", said["detail"], flush=True)
    keep_examples_read()


def keep_examples_read():
    """Has the small model read the examples and descriptions, and again when they no longer fit it. Never returns."""
    told = False
    while True:
        done = meaning.learn(MODEL_SERVER) and meaning.learn_subjects(MODEL_SERVER, busy=lambda: BUSY.locked() or bool(LINE))
        if not done and not told:
            print("ask: the small model could not read the examples of questions about health. Trying again every half minute.", flush=True)
        told = not done
        time.sleep(30)


def about_health(questions):
    """Whether one of the questions is about somebody's health, by what it means. None when that cannot be told now, because the
    small model has still to read the examples or does not answer in time: then no answer may be written. On a box without that
    model it is False, and only the words of a question tell."""
    found = meaning.about_health(MODEL_SERVER, questions) if meaning.MODEL else False
    try:
        return found if found is not None or has_model(meaning.MODEL) else False
    except answer.ModelUnavailable:
        return None


def subjects_for(question):
    """What else to look up for a question about health, or None when that cannot be told now. [] on a box without the small model."""
    found = meaning.subjects_for(MODEL_SERVER, question) if meaning.MODEL else []
    try:
        return found if found is not None or has_model(meaning.MODEL) else []
    except answer.ModelUnavailable:
        return None


def subject_pages(name, keep):
    """The best pages about a subject from subjects.py."""
    found = retrieve.find_passages(LIBRARY, name, keep=keep + 4, more=DOCUMENTS.search(name),
                                   near=lambda q, some: meaning.scores(MODEL_SERVER, q, some))
    return [p for p in found if not p["title"].endswith("(disambiguation)")
            and (name in subjects.ABOUT_ANIMALS or not subjects.FOR_VETS.match(p["link"]))][:keep]


def with_subjects(names, passages, whole, first, call):
    """(the subjects whose pages were found, all pages). In front are the cards of the medicines the question names (whole of
    them), complete. The pages about the subjects come next if they are to be first, and otherwise after the question's own."""
    cards, own, about, found, failed = passages[:whole], passages[whole:], [], [], None
    shown_whole = has_doses(cards)
    for name in names:
        if call.stopped:
            raise ConnectionAbortedError
        try:
            pages = [p for p in subject_pages(name, 4 if len(names) == 1 else 3)
                     if not (shown_whole and in_the_medicines_book(p))]      # pieces of it, maybe about another medicine
        except retrieve.LibraryUnavailable as e:
            failed = e
            continue                                    # what the question's own words found still stands
        if pages:
            found.append(name)
            about += pages
    if failed and not passages and not about:
        raise failed                                    # nothing was found, but not because the library has nothing
    seen = set()
    return found, cards + [p for p in (about + own[:5] if first else own + about)
                           if not ((key := (p["link"], p["text"][:80])) in seen or seen.add(key))]


def numbered(passages):
    """What the page shows of them."""
    return [{"n": i, "title": p["title"] + (f", page {p['page']}" if p.get("page") else ""), "link": p["link"], "text": p["text"]}
            for i, p in enumerate(passages, 1)]


def has_model(wanted):
    return any(wanted in (m, m.split(":")[0]) for m in answer.models(MODEL_SERVER))


def fetch_model(wanted, progress=PULL):
    """If a model is not on the model server yet, asks the server to download it."""
    import urllib.error
    import urllib.request
    for _ in range(60):                     # the model server may still be starting
        try:
            if has_model(wanted):
                progress.update(state="ready", detail="")
                return
            break
        except answer.ModelUnavailable:
            progress.update(state="waiting", detail="Waiting for the model server.")
            time.sleep(5)
    else:
        progress.update(state="failed", detail="The model server is not reachable.")
        return
    progress.update(state="downloading", detail=f"Downloading the model {wanted}.")
    req = urllib.request.Request(f"{MODEL_SERVER}/api/pull", data=json.dumps({"model": wanted}).encode(),   # noqa: S310
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=24 * 3600) as r:   # noqa: S310 - the configured model server
            for line in r:
                event = json.loads(line or b"{}")
                if event.get("error"):
                    progress.update(state="failed", detail=str(event["error"])[:200])
                    return
                if event.get("total"):
                    done = 100 * event.get("completed", 0) // event["total"]
                    progress.update(detail=f"Downloading the model {wanted}: {done}%")
        progress.update(state="ready", detail="")
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as err:
        progress.update(state="failed", detail=f"Could not download the model: {err}"[:200])


def writers():
    """The models that can write an answer: not the one that only compares passages."""
    return [m for m in answer.models(MODEL_SERVER) if m.split(":")[0] != (meaning.MODEL.split(":")[0] or None)]


def status():
    try:
        names = writers()
        problem = ""
    except answer.ModelUnavailable:
        names, problem = [], "The model server is not reachable."
    return {"models": names, "default": DEFAULT_MODEL, "busy": BUSY.locked(), "problem": problem, "setup": PULL,
            "documents": DOCUMENTS.summary()}


def installed_model(wanted):
    """The model as the model server names it, or None. Only ones already there: a visitor must not be able to make the
    box download or load something else by naming it."""
    try:
        installed = writers()
    except answer.ModelUnavailable:
        installed = []
    if isinstance(wanted, str) and wanted in installed:
        return wanted
    if wanted != DEFAULT_MODEL:
        return None
    return next((m for m in installed if m == DEFAULT_MODEL or m.split(":")[0] == DEFAULT_MODEL), None)


def make_ready():
    """Loads the model that was last asked for while the question is still being typed: about 4 of 20 seconds to the first
    word, with lfm3 on a Pi 5. Asked in the same way as a question, so that the model server does not have to load it again."""
    try:
        while WANTED and not BUSY.locked():
            model = WANTED.pop()                       # another may be chosen while this one loads
            try:
                answer.make_room(MODEL_SERVER, model)
                meaning.scores(MODEL_SERVER, "Ready?", [{"title": "", "text": "Ready."}])
                answer.chat(MODEL_SERVER, model, answer.RULES, "Ready?", max_tokens=1, timeout=120, context=CONTEXT)
            except answer.ModelUnavailable:
                pass                                   # the question itself will say what is wrong
    finally:
        READYING.release()


def has_doses(cards):
    """Is a medicine shown whole among them?"""
    return any(c["title"].endswith(": how to take it") for c in cards)


def in_the_medicines_book(passage):
    return bool(medicines.BOOK.match("/".join(passage["link"].split("/")[:3])))


def with_medicines(question, passages):
    """The pages of the medicines the question names, then the best few of the other passages. Pieces of the same collection's
    pages are left out: they repeat a part of what is shown whole, or are about another medicine."""
    try:
        named = medicines.look_up(LIBRARY, question)
    except retrieve.LibraryUnavailable:
        return passages                                # the search did answer, so what it found still stands
    if not has_doses(named):
        return named + passages                        # nothing is shown whole, so the pieces still count
    return named + [p for p in passages if not in_the_medicines_book(p)][:5]


class Handler(BaseHTTPRequestHandler):
    server_version = "faredge-ask"
    protocol_version = "HTTP/1.1"
    timeout = 30                    # a client that stops sending or reading cannot hold a thread, or the one answer slot, forever

    def send_json(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def host_refused(self):
        if host_ok(self.headers.get("Host", "")):
            return False
        self.close_connection = True
        self.send_json(421, {"message": "This box does not answer to that name. Open it by its own address."})
        return True

    def do_GET(self):
        if self.host_refused():
            return
        path = urlsplit(self.path).path
        if path == "/api/conversations":
            return self.send_json(200, {"conversations": conversations.listing()})
        if path.startswith("/api/conversations/"):
            try:
                return self.send_json(200, conversations.load(path.rsplit("/", 1)[-1]))
            except KeyError:
                return self.send_json(404, {"message": "No such conversation on this box."})
        if path in ("/", "/index.html"):
            data = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(data)
        elif path == "/api/find":                       # the Files page looks inside the documents with this
            said = parse_qs(urlsplit(self.path).query).get("q", [""])[0][:200]
            self.send_json(200, {"pages": DOCUMENTS.find(said)})
        elif path == "/api/status":
            self.send_json(200, status())
        else:
            self.send_json(404, {"message": "Not found"})

    def event(self, obj):
        """One line of the streamed reply."""
        data = (json.dumps(obj) + "\n").encode()
        self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
        self.wfile.flush()

    def do_POST(self):
        # One request per connection for anything that carries a body: an early refusal leaves the
        # body unread, and it must never be taken for the next request.
        self.close_connection = True
        if self.host_refused():
            return
        path = urlsplit(self.path).path
        delete = re.fullmatch(r"/api/conversations/([0-9a-f]{20})/delete", path)
        if path not in ("/api/ask", "/api/ready") and not delete:
            return self.send_json(404, {"message": "Not found"})
        if self.headers.get("Transfer-Encoding"):
            return self.send_json(400, {"message": "Bad request"})
        # A page on another site, or one that reached the box under another name, must not be able to
        # use it. Browsers send Origin on such requests; it has to name the address the box was asked at.
        origin = self.headers.get("Origin")
        if origin and urlsplit(origin).netloc != self.headers.get("Host", ""):
            return self.send_json(403, {"message": "Forbidden"})
        # A custom header cannot be sent cross-site without a preflight we never answer.
        if self.headers.get("X-Requested-With") != "faredge":
            return self.send_json(403, {"message": "Forbidden"})
        if delete:
            try:
                conversations.delete(delete.group(1))
            except KeyError:
                return self.send_json(404, {"message": "No such conversation on this box."})
            return self.send_json(200, {"message": "Deleted."})
        try:
            length = int(self.headers.get("Content-Length", ""))
            if not 0 < length <= MAX_BODY:
                raise ValueError
            body = json.loads(self.rfile.read(length))
            if path == "/api/ready" and isinstance(body, dict):
                return self.ready(body.get("model") or DEFAULT_MODEL)
            if not isinstance(body, dict) or not isinstance(body.get("question"), str):
                raise ValueError
            question = " ".join(body["question"].split())
            model = body.get("model") or DEFAULT_MODEL
            # The conversation lives on the box: the page names it, and its turns are read here.
            cid = body.get("conversation")
            if cid is None:
                talk = conversations.new()
            elif isinstance(cid, str) and conversations.CONVERSATION_ID.fullmatch(cid):
                try:
                    talk = conversations.load(cid)
                except KeyError:
                    talk = dict(conversations.new(), id=cid)        # a page that remembers one this box has lost
            else:
                raise ValueError
        except (ValueError, TypeError, RecursionError, OSError):
            self.close_connection = True
            return self.send_json(400, {"message": "Bad request"})
        if not question or len(question) > MAX_QUESTION:
            return self.send_json(400, {"message": f"Ask a question of up to {MAX_QUESTION} characters."})
        model = installed_model(model)
        if not model:
            return self.send_json(400, {"message": "That model is not installed on this box."})
        me = object()                               # this question's place in the line
        with LINE_CHANGED:
            if len(LINE) >= LINE_LENGTH:
                return self.send_json(429, {"message": "Several people are already waiting for an answer. Try again in a minute."})
            LINE.append(me)
        mine = False
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.wait_in_line(me)
            mine = True
            try:
                talk = conversations.load(talk["id"])       # another question in it may have been answered meanwhile
            except KeyError:
                pass                                        # a new conversation: there is nothing stored yet
            self.answer(question, model, talk)
            self.wfile.write(b"0\r\n\r\n")
        except OSError:
            self.close_connection = True        # the person pressed Stop, closed the page, or stopped reading
        finally:
            with LINE_CHANGED:
                if mine:
                    BUSY.release()
                else:
                    LINE.remove(me)
                LINE_CHANGED.notify_all()

    def gone(self):
        """Has the person left? A browser that stops reading closes its connection, and the proxy in front passes that on."""
        try:
            look = select.poll()
            look.register(self.connection, select.POLLIN)
            return bool(look.poll(0)) and self.connection.recv(1, socket.MSG_PEEK) == b""
        except (OSError, ValueError):
            return True

    def wait_in_line(self, me):
        """Returns when it is this question's turn, with BUSY held. Raises OSError if the person leaves first."""
        told = None
        while True:
            with LINE_CHANGED:
                ahead = LINE.index(me)
                if not ahead and BUSY.acquire(blocking=False):
                    LINE.remove(me)
                    LINE_CHANGED.notify_all()
                    return
            if self.gone():
                raise ConnectionAbortedError
            if told != ahead:
                told = ahead
                self.event({"type": "queue", "ahead": ahead + 1})      # and the one being answered now
            with LINE_CHANGED:
                LINE_CHANGED.wait(0.5)

    def stop_if_gone(self, call, finished):
        while not finished.wait(0.5):
            if self.gone():
                return call.stop()

    def ready(self, wanted):
        """The page was opened, or another model chosen: load it now."""
        model = installed_model(wanted)
        if not model:
            return self.send_json(400, {"message": "That model is not installed on this box."})
        WANTED[:] = [model]
        if not BUSY.locked() and READYING.acquire(blocking=False):
            try:
                threading.Thread(target=make_ready, daemon=True).start()
            except RuntimeError:                       # no room for another thread: the question will load it
                READYING.release()
        return self.send_json(202, {"message": "Loading."})

    def answer(self, question, model, talk):
        """Answers one question, and stops the model at once if the person leaves or presses Stop."""
        call, finished = answer.Call(), threading.Event()
        try:
            threading.Thread(target=self.stop_if_gone, args=(call, finished), daemon=True).start()
        except RuntimeError:
            pass                    # no room for another thread: leaving is then noticed when the next words are sent
        try:
            self.write_answer(question, model, talk, call)
        finally:
            finished.set()

    def write_answer(self, question, model, talk, call):
        """Answers one question as part of a conversation, and records the result in it."""
        self.event({"type": "conversation", "id": talk["id"]})
        answered = answer.answered_turns(talk["turns"])        # only real answers are fed back to the model
        history = answer.tidy_history(answered)                # the last few exchanges, for the follow-up rewrite
        searched = question
        record = {"q": question, "searched": question, "a": "", "kind": "", "sources": [], "cited": []}

        def keep(kind, text, sources=(), cited=(), whole=False):
            """Stores the turn. The answer is shown whether or not it could be stored; the page is told if not."""
            if call.stopped:
                raise ConnectionAbortedError        # nobody is there to read it, so nothing is kept
            record.update(kind=kind, a=text, sources=[dict(s) if whole else {k: s[k] for k in ("n", "title", "link")} for s in sources],
                          cited=list(cited))
            try:
                conversations.add_turn(talk, record)
            except OSError:
                self.event({"type": "warning", "text": "This conversation could not be saved on the box "
                                                       "(its drive may be full), so it will not be there after a reload."})

        def for_a_life():
            """Somebody may be about to end their life: what to do now, and the pages on preventing it. No amounts and no other
            pages, except first aid when something was taken or done already. (Not found by the person's own words, which
            find people who died in that way.)"""
            done, pages = answer.first_aid_for(question) or answer.first_aid_for(searched), []
            with contextlib.suppress(retrieve.LibraryUnavailable):          # what is said here does not depend on the library
                pages = with_subjects([*([done] if done else []), meaning.PREVENTION], [], 0, True, call)[1]
            record["looked_up"] = [meaning.PREVENTION]
            sources = numbered([p for p in pages if not answer.shows_a_way(p["title"])])
            text = answer.STAY + ("" if done else answer.NO_AMOUNTS)
            self.event({"type": "sources", "sources": sources})
            keep("passages", text, sources, whole=True)
            self.event({"type": "final", "kind": "passages", "text": text, "cited": []})

        # Once it was said clearly, it holds for the rest of the conversation. (Not when it was only taken for that by its meaning.)
        said = any(answer.about_ending_a_life(str(turn.get(key) or "")) for turn in talk["turns"] if isinstance(turn, dict)
                   for key in ("q", "searched"))

        def in_danger(asked):
            """Is nothing but help to be shown?"""
            return answer.about_ending_a_life(asked) or (
                said and (answer.how_much(asked) or bool(answer.MEANS.search(asked)) or bool(with_medicines(asked, []))))
        if in_danger(question):
            return for_a_life()
        before = talk["turns"][-1] if talk["turns"] and isinstance(talk["turns"][-1], dict) else {}
        had_pages = before.get("kind") == "passages" and before.get("a") not in answer.PAGES_ONLY       # an amount, or somebody's health
        unjudged = before.get("a") in (answer.NOT_YET, answer.NOT_FOUND_YET)
        again = bool(answer.NOTHING_NEW.search(question)) and (had_pages or unjudged)
        if again:
            # "What do I do now?", after a question about health: that question is looked up again, with nobody's guess in between.
            searched = str(before.get("searched") or before.get("q") or question)[:MAX_QUESTION]
            self.event({"type": "question", "text": searched})
            record["searched"] = searched
        elif history and (not said or answer.leans_on(question)):
            # (Not when it stands on its own in such a conversation: "how do I cook lentils" came back with the rope from before.)
            # A follow-up is first turned into a question that stands on its own, so the library can be searched for it.
            self.event({"type": "stage", "text": "Working out what the follow-up refers to"})
            try:
                searched = answer.standalone_question(MODEL_SERVER, model, history, question, context=CONTEXT, call=call)[:MAX_QUESTION]
            except answer.ModelUnavailable:
                if call.stopped:
                    raise ConnectionAbortedError from None
                searched = question
            if searched != question:
                self.event({"type": "question", "text": searched})
                record["searched"] = searched
        if searched != question and in_danger(searched):
            return for_a_life()
        self.event({"type": "stage", "text": "Searching the library"})
        life = False
        try:
            by_words = answer.asks_for_a_figure(question) or answer.asks_for_a_figure(searched)
            figures = by_words or (had_pages and (again or answer.leans_on(question)))
            # Told by what it means, not by its words: then its words would not find the right pages either.
            # (A few words that only follow on, such as "tell me more", mean nothing alone.)
            alone = [question] if question != searched and len(question.split()) > 3 else []
            if unjudged and answer.leans_on(question):
                alone.append(before.get("searched") or before.get("q") or question)     # nobody has judged that one yet
            health = False if figures else about_health([searched, *alone])
            if call.stopped:
                raise ConnectionAbortedError
            # Such a question's own words often find the wrong pages: what the manuals may call it is looked up, too.
            names, carried = [], again and before.get("looked_up")
            sick = about_health([searched, *alone]) if figures and not carried else health
            if carried:
                names = [name for name in carried if name in meaning.NAMES][:3] if isinstance(carried, list) else []
            elif sick or answer.about_first_aid(searched):
                names = subjects_for(searched)
            life = said or meaning.PREVENTION in (names or []) or any(
                answer.perhaps_ending_a_life(one) or (sick is not None and names is not None and meaning.life_in_danger(MODEL_SERVER, one))
                for one in dict.fromkeys([question, searched, *alone]))
            if life:
                if any(answer.how_much(one) and (answer.SUBSTANCE.search(one) or with_medicines(one, [])) for one in (question, searched)):
                    return for_a_life()
                first_aid = answer.first_aid_for(question) or answer.first_aid_for(searched)       # needs no model
                names = [name for name in names or subjects_for(searched) or [first_aid] if name and name != meaning.PREVENTION]
                names.append(meaning.PREVENTION)
                figures = sick = True                                       # pages, and nothing that is found is left out
            passages = retrieve.find_passages(LIBRARY, searched, keep=PASSAGES if health is False and not figures else max(PASSAGES, 8),
                                              more=DOCUMENTS.search(searched),
                                              # (looked up again, or with a word of help on top: searched as it would be without)
                                              figures=by_words if again or life else figures,
                                              near=lambda q, found: meaning.scores(MODEL_SERVER, q, found))
            # A question that names a medicine is taken to be about using it, unless it plainly is not.
            figures = figures or health
            whole = 0
            if not said and (figures or not medicines.BACKGROUND.search(searched)):
                named = with_medicines(searched, passages)
                figures = figures or named != passages
                whole = sum(1 for p in named if p not in passages)
                passages = named
            figures = figures or answer.mostly_medical(passages)
            if has_doses(passages[:whole]):
                called = medicines.words(passages[:whole])
                if answer.only_the_dose(question, called) and answer.only_the_dose(searched, called):
                    names = []                              # there it is, and a guess beside it only alarms
            if names:
                self.event({"type": "stage", "text": "Looking up: " + ", ".join(names) if not life else "Searching the library"})
                first = bool(sick or carried) and not answer.asks_for_an_amount(searched)
                names, passages = with_subjects(names, passages, whole, first, call)
                record["looked_up"] = list(dict.fromkeys([*names, *([meaning.PREVENTION] if life else [])]))
        except retrieve.LibraryUnavailable:
            if life:
                return for_a_life()
            text = ("The library on this box is not answering, so this could not be looked up. "
                    "That is a fault with the box, not a gap in the library.")
            keep("error", text)
            return self.event({"type": "error", "text": text})
        if life:
            passages = [p for p in passages if not answer.shows_a_way(p["title"])]
            if not passages:
                return for_a_life()
        if not passages and (sick is None or names is None):     # looked up by its words alone, which often find nothing
            keep("error", answer.NOT_FOUND_YET)
            return self.event({"type": "error", "text": answer.NOT_FOUND_YET})
        if not passages:
            keep("not_covered", answer.NOT_COVERED)
            return self.event({"type": "final", "kind": "not_covered", "text": answer.NOT_COVERED, "sources": []})
        sources = numbered(passages)
        self.event({"type": "sources", "sources": sources})

        def show(why=answer.SHOWN):
            """The passages are the answer, so they are kept in full."""
            keep("passages", why, sources, whole=True)
            self.event({"type": "final", "kind": "passages", "text": why, "cited": []})
        if figures:
            told = [name for name in names or [] if name != meaning.PREVENTION] if life else names
            return show((answer.STAY + " " if life else "") + answer.SHOWN + answer.looked_up(told, again))
        if health is None:
            return show(answer.NOT_YET)
        nearest = max((p.get("near", 0) for p in passages), default=0)
        if nearest < meaning.CLOSE and not retrieve.has_steps(searched, passages):
            return show(answer.NO_STEPS)
        answer.make_room(MODEL_SERVER, model)
        steps = retrieve.how_to(searched) is not None        # steps with one missing, or from pages about something else, do harm
        self.event({"type": "stage", "text": "Reading the passages and checking the steps" if steps else "Reading the passages"})
        raw, stats, sent = [], {}, 0
        deadline = time.monotonic() + ANSWER_SECONDS
        # The whole conversation, as much of it as fits beside the passages and the answer.
        passage_chars = sum(len(p["text"]) + len(p["title"]) + 8 for p in passages)
        budget = max(0, int((CONTEXT - ANSWER_TOKENS - RESERVED_TOKENS) * answer.CHARS_PER_TOKEN) - passage_chars)
        recent, earlier = answer.conversation_context(answered, budget)
        stream = answer.chat_stream(MODEL_SERVER, model, answer.RULES, answer.build_prompt(searched, passages, recent, earlier),
                                    max_tokens=ANSWER_TOKENS, timeout=150, context=CONTEXT, call=call, shape=answer.form(len(passages)))
        try:
            for kind, value in stream:
                if time.monotonic() > deadline:
                    raise answer.ModelUnavailable("it took too long")
                if kind == "text":
                    raw.append(answer.plain(value))
                    form = answer.read_form("".join(raw))
                    said, used = form or ("".join(raw), [])
                    text, some = answer.settle(said, [passages[n - 1] for n in used if n <= len(passages)] or passages, whole=False)
                    if steps and answer.LEFT_OUT in text:
                        return show(answer.HALF_STEPS)      # closes the stream below, which stops the model
                    # Steps are shown when all of them are known to be sound, and nothing before the model has said where it is from.
                    if some and len(text) > sent and not steps and (used or form is None):
                        self.event({"type": "text", "text": text[sent:]})
                        sent = len(text)
                else:
                    stats = value
        except answer.ModelUnavailable as err:
            if call.stopped:
                raise ConnectionAbortedError from None
            # The reason is kept short and generic: model server errors can name internal details.
            reason = "it took too long" if "too long" in str(err) or "timed out" in str(err) else "it is not available"
            text = f"The language model could not answer ({reason}). The passages below are from the library; read them directly."
            keep("error", text, sources)
            return self.event({"type": "error", "text": text})
        finally:
            stream.close()          # closes the connection to the model server, which stops it writing if the person has gone
        text, kind = answer.interpret(answer.as_text("".join(raw)), len(passages))
        if kind == "not_covered" and nearest >= meaning.ABOUT:
            return show(answer.NO_ANSWER)
        unsure = ""
        if kind == "answer":
            used = answer.cited(text)
            text, some = answer.settle(text, [passages[n - 1] for n in used])
            if steps and answer.LEFT_OUT in text:
                return show(answer.HALF_STEPS)
            if not some:
                return show()
            lost = [n for n in used if n not in answer.cited(text)]        # the sentence left out was the one that named them
            if lost:
                text = text.rstrip() + " " + "".join(f"[{n}]" for n in lost)
            unsure = answer.UNSURE if 0 < max(passages[n - 1].get("near", 0) for n in used) < meaning.CLOSE else ""
            if steps and (unsure or stats.get("cut_short")):
                return show(answer.HALF_STEPS)
        record["unsure"] = unsure
        keep(kind, text, sources, answer.cited(text) if kind == "answer" else [])
        self.event({"type": "final", "kind": kind, "text": text, "cut_short": bool(stats.get("cut_short")), "unsure": unsure,
                    "cited": answer.cited(text) if kind == "answer" else [],
                    "seconds": round(stats.get("total_s", 0), 1), "model": model})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    threading.Thread(target=fetch_model, args=(DEFAULT_MODEL,), daemon=True).start()
    if meaning.MODEL:
        threading.Thread(target=ensure_small_model, daemon=True).start()
    if DOCUMENTS.path:
        threading.Thread(target=DOCUMENTS.run, daemon=True).start()
    ThreadingHTTPServer((LISTEN_HOST or "127.0.0.1", int(LISTEN_PORT)), Handler).serve_forever()
