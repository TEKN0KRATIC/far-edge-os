#!/usr/bin/env python3
"""The Files page: a read-only shelf of what is stored on the box, and the catalogue behind it.

It runs as a user of its own with no other rights, because it reads files that came from anywhere.
It never writes to the content drive. The catalogue is kept as plain JSON (CATALOG) for other programs.
"""
import ipaddress
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

import shelf

ROOT = os.environ.get("ZIM_DIR", "/srv/zim")
CATALOG = os.environ.get("FILES_CATALOG", "/var/lib/faredge-files/catalog.json")
LISTEN_HOST, _, LISTEN_PORT = os.environ.get("FILES_LISTEN", "127.0.0.1:8084").rpartition(":")
EVERY = 30                      # seconds between looks at the drive
BOX_NAMES = {n.strip().lower() for n in os.environ.get("BOX_NAMES", "").split(",") if n.strip()}
PRIVATE_ENDINGS = (".local", ".lan", ".home.arpa", ".internal", ".localhost")
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html"), encoding="utf-8") as _f:
    PAGE = _f.read()

shown = {"updated": "", "items": []}
served = b'{"updated": "", "items": []}'      # the same, as it is sent: made once per change, not once per visitor
unsaved = False                 # the last write of the catalogue failed
paths = set()                   # the documents that may be opened: exactly those in the catalogue


def host_ok(host):
    """Only the box's own names, so that a page elsewhere cannot read documents through "DNS rebinding"
    (the same rule as admin/admin.py, where it is explained)."""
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
        return "." not in name or name.endswith(PRIVATE_ENDINGS) or name in BOX_NAMES


def show(catalog):
    global shown, served, paths
    shown, served = catalog, json.dumps(catalog).encode()
    paths = {i["path"][len("files/"):] for i in catalog["items"] if i.get("source") == "files"}


def load():
    try:
        with open(CATALOG, encoding="utf-8") as f:
            kept = json.load(f)
        if isinstance(kept, dict) and isinstance(kept.get("items"), list):
            show(kept)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass                    # none yet, or damaged: it is made again


def refresh():
    """Looks at the drive once; the catalogue is written only when something has changed."""
    items = shelf.scan(ROOT, shown["items"], publish)
    if shown["updated"] and items == shown["items"] and not unsaved:
        return False
    publish(items)
    return True


def publish(items):
    """Shows a new catalogue, and keeps it on disk. If that fails (a full drive), the next look tries again."""
    global unsaved
    unsaved = True
    show({"updated": time.strftime("%Y-%m-%d %H:%M:%S"), "change": time.time_ns(), "items": items})
    new = CATALOG + ".new"
    with open(new, "w", encoding="utf-8") as f:
        json.dump(shown, f, ensure_ascii=False, indent=1)
    os.chmod(new, 0o644)
    os.replace(new, CATALOG)
    unsaved = False


def watch():
    while True:
        try:
            refresh()
        except Exception as err:        # noqa: BLE001 (one bad look must not end the watching)
            print(f"files: could not update the catalogue: {type(err).__name__}: {err}", flush=True)
        time.sleep(EVERY)


class Handler(BaseHTTPRequestHandler):
    server_version = "faredge"
    timeout = 30

    def send(self, code, body, ctype):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        for key, value in (("Content-Type", ctype + "; charset=utf-8"), ("Content-Length", str(len(data))),
                           ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY")):
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlsplit(self.path).path
        if not host_ok(self.headers.get("Host", "")):
            self.close_connection = True
            return self.send(421, "This box does not answer to that name. Open it by its own address.", "text/plain")
        if path == "/":
            return self.send(200, PAGE, "text/html")
        if path == "/api/catalog":
            return self.send(200, served, "application/json")
        if path == "/check":            # the proxy asks this before it hands over a document
            wanted = unquote(self.headers.get("X-Forwarded-Uri", "").split("?", 1)[0]).lstrip("/")
            return self.send(200, "", "text/plain") if wanted in paths else self.send(404, "Not found", "text/plain")
        return self.send(404, "Not found", "text/plain")

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    os.umask(0o022)
    load()
    threading.Thread(target=watch, daemon=True).start()
    ThreadingHTTPServer((LISTEN_HOST or "127.0.0.1", int(LISTEN_PORT)), Handler).serve_forever()
