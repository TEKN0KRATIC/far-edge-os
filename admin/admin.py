#!/usr/bin/env python3
"""prepperbox update page: status for everyone, Update/Pause/Resume behind a password."""
import base64, fcntl, hashlib, hmac, json, os, shlex, subprocess, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

# Every path can be overridden from the environment, which is how the tests run it.
STATE = os.environ.get("PREPPERBOX_STATE_DIR", "/var/lib/prepperbox")
HISTORY = os.environ.get("PREPPERBOX_HISTORY", "/var/log/prepperbox-updates.log")
HASH_FILE = os.environ.get("PREPPERBOX_ADMIN_HASH", "/etc/prepperbox.admin")
LOCK_FILE = os.environ.get("PREPPERBOX_LOCK_FILE", "/run/prepperbox.flock")
LOCK_INFO = LOCK_FILE + ".info"
ZIM_DIR = os.environ.get("ZIM_DIR", "/srv/zim")
# Where to listen. Only this machine by default: the proxy in front adds HTTPS and is what the network reaches.
LISTEN_HOST, _, LISTEN_PORT = os.environ.get("ADMIN_LISTEN", "127.0.0.1:8082").rpartition(":")
# The command that performs an action; "sudo -n prepperbox" on a real box.
DEFAULT_CMD = "sudo -n /usr/local/sbin/prepperbox"
CMD = shlex.split(os.environ.get("PREPPERBOX_CMD") or DEFAULT_CMD)
ACTIONS = ("update", "pause", "resume")


def read_version():
    """The release this copy came from: the VERSION file one folder above admin/."""
    try:
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "VERSION")) as f:
            return f.readline().strip() or "unknown"
    except OSError:
        return "unknown"


VERSION = read_version()
# How this box was installed; the installer passes these to the service. Shown on the page, nothing more.
MODE = {"content": os.environ.get("CONTENT", "full"), "hotspot": os.environ.get("HOTSPOT", "1"),
        "tls": os.environ.get("TLS", "off"), "upstream": os.environ.get("UPSTREAM", ""),
        "ask": os.environ.get("ASK", "0")}


def read(name):
    try:
        with open(os.path.join(STATE, name)) as f:
            return f.read().strip()
    except OSError:
        return ""


def lock_holder():
    """What is running right now ("update" or "install"), or "" if nothing is.

    The script holds an exclusive kernel lock (flock) on LOCK_FILE for as long as
    it runs, and the kernel drops it the moment that process ends. Trying to take
    a shared lock without waiting therefore tells us, without root and without
    disturbing anything, whether a run is in progress.
    """
    try:
        fd = os.open(LOCK_FILE, os.O_RDONLY)
    except OSError:
        return ""                      # no lock file: nothing has run since boot
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except OSError:
        pass                           # could not get it: someone holds it
    else:
        return ""                      # got it at once: nobody is running
    finally:
        os.close(fd)                   # also drops our shared lock, if we got one
    try:
        with open(LOCK_INFO) as f:
            return (f.read().split() + ["", "update"])[1]
    except OSError:
        return "update"                # held, but the note is not written yet


def status():
    state, holder = read("state"), lock_holder()
    alive = holder == "update"            # a background update the page can pause
    if state == "running" and not holder:
        state = "interrupted"
    files = []
    try:
        for name in sorted(os.listdir(ZIM_DIR)):
            if name.endswith(".zim"):
                path = os.path.join(ZIM_DIR, name)
                st = os.stat(path)
                files.append({"name": name, "size": st.st_size, "incomplete": os.path.exists(path + ".part"),
                              "downloaded": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))})
    except OSError:
        pass
    current, have = read("current"), 0
    if current:
        try:
            have = os.path.getsize(os.path.join(ZIM_DIR, current))
        except OSError:
            pass
    try:
        with open(HISTORY) as f:
            history = [line.rstrip("\n") for line in f.readlines()[-40:]][::-1]
    except OSError:
        history = []
    total = read("total")
    return {"state": state or "never updated", "running": alive, "started": read("started"),
            "finished": read("finished"), "phase": read("phase"), "current": current, "have": have,
            "total": int(total) if total.isdigit() else 0, "files": files, "history": history,
            "now": time.strftime("%Y-%m-%d %H:%M:%S"), "version": VERSION, **MODE}


def hash_matches(stored, password):
    """Check a password against the stored hash.

    Current format: pbkdf2_sha256$<rounds>$<salt hex>$<digest hex>.
    Boxes installed by an older version have <salt>$<sha256 hex>; that still works
    until the admin password is next set, when it is replaced by the current format.
    """
    parts = stored.strip().split("$")
    try:
        if len(parts) == 4 and parts[0] == "pbkdf2_sha256":
            rounds = int(parts[1])
            if not 1 <= rounds <= 10_000_000:
                return False
            digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(parts[2]), rounds).hex()
            return hmac.compare_digest(digest, parts[3])
        if len(parts) == 2:
            return hmac.compare_digest(hashlib.sha256((parts[0] + password).encode()).hexdigest(), parts[1])
    except (ValueError, TypeError):      # a damaged file must never match, or crash the request
        pass
    return False


def password_ok(header):
    try:
        with open(HASH_FILE) as f:
            stored = f.read()
        scheme, encoded = header.split(" ", 1)
        if scheme.lower() != "basic":
            return False
        password = base64.b64decode(encoded, validate=True).decode().split(":", 1)[1]
    except Exception:
        return False
    return hash_matches(stored, password)


class Throttle:
    """Limits password attempts for everyone at once, however many connections are used.

    At most MAX_ATTEMPTS passwords are checked in any WINDOW seconds. An attempt is
    counted BEFORE its password is checked, so a burst of parallel requests cannot
    all slip through, and each check is slow on purpose, so the limit also caps the
    work a stranger can make the box do. A correct password clears the count.
    """
    MAX_ATTEMPTS, WINDOW = 5, 60

    def __init__(self):
        self.lock = threading.Lock()
        self.failures = []          # times of attempts not (yet) known to be correct

    def reserve(self, now=None):
        """Claim one attempt. Returns 0 if it may go ahead, else the seconds to wait."""
        now = time.monotonic() if now is None else now
        with self.lock:
            self.failures = [t for t in self.failures if now - t < self.WINDOW]
            if len(self.failures) >= self.MAX_ATTEMPTS:
                return max(1, int(self.WINDOW - (now - self.failures[0])) + 1)
            self.failures.append(now)
            return 0

    def succeeded(self):
        with self.lock:
            self.failures = []


THROTTLE = Throttle()
VERIFY = threading.Lock()       # one slow password check at a time

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html"), encoding="utf-8") as _f:
    PAGE = _f.read()


class Handler(BaseHTTPRequestHandler):
    server_version = "prepperbox"

    def send(self, code, body, ctype="application/json", extra=None):
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ("/", "/index.html"):
            self.send(200, PAGE, "text/html")
        elif path == "/api/status":
            self.send(200, status())
        else:
            self.send(404, {"ok": False, "message": "Not found"})

    def do_POST(self):
        path = urlsplit(self.path).path
        action = path.rsplit("/", 1)[-1]
        if path != "/api/" + action or action not in ACTIONS:
            return self.send(404, {"ok": False, "message": "Not found"})
        # A custom header cannot be sent cross-site without a preflight we never answer.
        if self.headers.get("X-Requested-With") != "prepperbox":
            return self.send(403, {"ok": False, "message": "Forbidden"})
        wait = THROTTLE.reserve()
        if wait:
            return self.send(429, {"ok": False, "message": f"Too many wrong passwords. Try again in {wait} seconds."},
                             extra={"Retry-After": str(wait)})
        with VERIFY:
            ok = password_ok(self.headers.get("Authorization", ""))
        if not ok:
            return self.send(401, {"ok": False, "message": "Wrong password"})
        THROTTLE.succeeded()
        try:
            run = subprocess.run([*CMD, action], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as err:
            return self.send(500, {"ok": False, "message": f"Could not run the {action} command: {type(err).__name__}"})
        text = (run.stdout + run.stderr).strip().splitlines()
        message = text[-1] if text else action
        for code in ("\x1b[1;32m==>\x1b[0m ", "\x1b[1;31mxx\x1b[0m  ", "\x1b[1;33m!!\x1b[0m  "):
            message = message.replace(code, "")
        self.send(200 if run.returncode == 0 else 409, {"ok": run.returncode == 0, "message": message})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer((LISTEN_HOST or "127.0.0.1", int(LISTEN_PORT)), Handler).serve_forever()
