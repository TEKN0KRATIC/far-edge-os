#!/usr/bin/env python3
"""The "Ask" page: questions answered from the box's own library by a local language model.

Serves one page and a small API. An answer is streamed as it is written, with the
passages it was drawn from. One question is answered at a time: a small machine
cannot usefully run two. Standard library only.
"""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import answer
import retrieve

# Where to listen. Only this machine by default: the proxy in front is what the network reaches.
LISTEN_HOST, _, LISTEN_PORT = os.environ.get("ASK_LISTEN", "127.0.0.1:8083").rpartition(":")
LIBRARY = os.environ.get("ASK_LIBRARY", "http://127.0.0.1:8081")       # the box's own kiwix-serve
MODEL_SERVER = os.environ.get("ASK_SERVER", "http://127.0.0.1:11434")  # any Ollama-compatible server
DEFAULT_MODEL = os.environ.get("ASK_MODEL", "lfm3")
MAX_QUESTION = 300
BUSY = threading.Lock()                     # one answer at a time
PULL = {"state": "idle", "detail": ""}      # progress of fetching the default model, shown on the page

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html"), encoding="utf-8") as _f:
    PAGE = _f.read()


def ensure_model():
    """If the default model is not on the model server yet, ask the server to download it. Runs once, in the background."""
    import urllib.error
    import urllib.request
    for _ in range(60):                     # the model server may still be starting
        try:
            if any(m == DEFAULT_MODEL or m.split(":")[0] == DEFAULT_MODEL for m in answer.models(MODEL_SERVER)):
                PULL.update(state="ready", detail="")
                return
            break
        except answer.ModelUnavailable:
            PULL.update(state="waiting", detail="Waiting for the model server.")
            time.sleep(5)
    else:
        PULL.update(state="failed", detail="The model server is not reachable.")
        return
    PULL.update(state="downloading", detail=f"Downloading the model {DEFAULT_MODEL}.")
    req = urllib.request.Request(f"{MODEL_SERVER}/api/pull", data=json.dumps({"model": DEFAULT_MODEL}).encode(),   # noqa: S310
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=24 * 3600) as r:   # noqa: S310 - the configured model server
            for line in r:
                event = json.loads(line or b"{}")
                if event.get("error"):
                    PULL.update(state="failed", detail=str(event["error"])[:200])
                    return
                if event.get("total"):
                    done = 100 * event.get("completed", 0) // event["total"]
                    PULL.update(detail=f"Downloading the model {DEFAULT_MODEL}: {done}%")
        PULL.update(state="ready", detail="")
    except (urllib.error.URLError, OSError, ValueError) as err:
        PULL.update(state="failed", detail=f"Could not download the model: {err}"[:200])


def status():
    try:
        names = answer.models(MODEL_SERVER)
        problem = ""
    except answer.ModelUnavailable:
        names, problem = [], "The model server is not reachable."
    return {"models": names, "default": DEFAULT_MODEL, "busy": BUSY.locked(), "problem": problem, "setup": PULL}


class Handler(BaseHTTPRequestHandler):
    server_version = "prepperbox-ask"
    protocol_version = "HTTP/1.1"

    def send_json(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlsplit(self.path).path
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
        if urlsplit(self.path).path != "/api/ask":
            return self.send_json(404, {"message": "Not found"})
        # A custom header cannot be sent cross-site without a preflight we never answer.
        if self.headers.get("X-Requested-With") != "prepperbox":
            return self.send_json(403, {"message": "Forbidden"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(min(length, 16384)) or b"{}")
            question = " ".join(str(body.get("question", "")).split())
            model = str(body.get("model") or DEFAULT_MODEL)
            history = answer.tidy_history(body.get("history"))
        except (ValueError, AttributeError):
            return self.send_json(400, {"message": "Bad request"})
        if not question or len(question) > MAX_QUESTION:
            return self.send_json(400, {"message": f"Ask a question of up to {MAX_QUESTION} characters."})
        if not BUSY.acquire(blocking=False):
            return self.send_json(429, {"message": "The box is answering another question. Try again in a moment."})
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.answer(question, model, history)
            self.wfile.write(b"0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError):
            pass                                # the person closed the page
        finally:
            BUSY.release()

    def answer(self, question, model, history=()):
        searched = question
        if history:
            # A follow-up is first turned into a question that stands on its own, so the library can be searched for it.
            self.event({"type": "stage", "text": "Working out what the follow-up refers to"})
            try:
                searched = answer.standalone_question(MODEL_SERVER, model, history, question)
            except answer.ModelUnavailable:
                searched = question
            if searched != question:
                self.event({"type": "question", "text": searched})
        self.event({"type": "stage", "text": "Searching the library"})
        try:
            passages = retrieve.find_passages(LIBRARY, searched)
        except retrieve.LibraryUnavailable:
            return self.event({"type": "error", "text": "The library on this box is not answering, so this could not be looked up. "
                                                        "That is a fault with the box, not a gap in the library."})
        if not passages:
            return self.event({"type": "final", "kind": "not_covered", "text": answer.NOT_COVERED, "sources": []})
        sources = [{"n": i, "title": p["title"], "link": p["link"], "text": p["text"]} for i, p in enumerate(passages, 1)]
        self.event({"type": "sources", "sources": sources})
        self.event({"type": "stage", "text": "Reading the passages"})
        raw, stats = [], {}
        try:
            for kind, value in answer.chat_stream(MODEL_SERVER, model, answer.RULES, answer.build_prompt(searched, passages, history)):
                if kind == "text":
                    raw.append(value)
                    self.event({"type": "text", "text": value})
                else:
                    stats = value
        except answer.ModelUnavailable as err:
            return self.event({"type": "error", "text": f"The language model is not answering ({str(err)[:160]}). "
                                                        "The passages below are from the library; read them directly."})
        text, kind = answer.interpret("".join(raw), len(passages))
        self.event({"type": "final", "kind": kind, "text": text, "cut_short": bool(stats.get("cut_short")),
                    "cited": answer.cited(text) if kind == "answer" else [],
                    "seconds": round(stats.get("total_s", 0), 1), "model": model})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    threading.Thread(target=ensure_model, daemon=True).start()
    ThreadingHTTPServer((LISTEN_HOST or "127.0.0.1", int(LISTEN_PORT)), Handler).serve_forever()
