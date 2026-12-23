"""Drives plugged into the box: which there are, and what is on one of them. Standard library only.

The faredge command runs this as root; the page only reads what it printed. A drive goes by an id made from
what it is (its device, its file system's own number, or the folder it is mounted at), so what the page names is
looked up again at the moment it is used: another drive in the same port has another id.

    drives.py look <folder> <content folder> <the box's own folders>...       the drives and what is on them, as JSON
    drives.py tell <file>                                                     that JSON in words
    drives.py tidy                                                            unmount what this box mounted; 1 if something stays
    drives.py open <id> ro|rw <folder> <content folder> <own folders>...      mount it where needed; prints the folder, its label,
                                                                              and "ours" if it is ours to unmount

A drive is only ever one of two things:
- something the owner mounted below <folder> (in Docker the container may not mount anything: the computer does that);
- a partition of a USB or other removable disk. Never one of a disk the system, the swap space or the box's own
  content is on: a Raspberry Pi often starts from a USB drive.
"""
import hashlib
import json
import os
import re
import signal
import stat
import subprocess
import sys
import time

# File systems a person's drive has. Anything else (an encrypted one, a member of an array) is left alone.
KINDS = {"vfat", "exfat", "ext2", "ext3", "ext4", "ntfs", "ntfs3", "fuseblk"}
NOT_OURS = {"iso9660", "udf", "hfsplus", "apfs"}               # not used for copying, but found on drives people carry about
MOUNTS = "/run/faredge-drives"                                # where this box mounts one itself, while it is used
MOUNTED_BY_PEOPLE = ("/media/", "/run/media/")                # where a desktop mounts a drive when it is plugged in
ZIM = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)_([0-9]{4}-[0-9]{2}[a-z]?)\.zim")
AREA = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
MOST = 500          # of anything listed: a drive can hold what it likes


def plain(text):
    """A name from outside, fit to be shown: no control characters, not too long."""
    return "".join(c for c in str(text or "") if c.isprintable())[:60].strip()


def drive_id(*parts):
    return hashlib.sha256("\n".join(str(p) for p in parts).encode("utf-8", "surrogateescape")).hexdigest()[:12]


def spelled_out(text):
    """A space in the system's own tables is written \\040."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), text)


def mounts(path="/proc/self/mountinfo"):
    """[(device number "8:1", mounted at, kind, read-only)] in the order they were mounted."""
    found = []
    with open(path, encoding="utf-8", errors="surrogateescape") as f:
        for line in f:
            left, _, right = line.partition(" - ")
            fields, after = left.split(), right.split()
            if len(fields) < 6 or not after:
                continue
            at = spelled_out(fields[4])
            options = set(fields[5].split(",")) | set(after[2].split(",") if len(after) > 2 else [])
            found.append((fields[2], at, after[0], "ro" in options))
    return found


def disks():
    """What lsblk knows of the disks. In a container it is not asked: it sees the computer's own disks there,
    the one the computer runs from too, but not that they are in use."""
    if any(os.path.exists(p) for p in ("/.dockerenv", "/run/.containerenv")):
        return []
    for places in ("MOUNTPOINTS", "MOUNTPOINT"):           # the first since util-linux 2.37: every place, not only one
        columns = "NAME,PATH,MAJ:MIN,TYPE,RM,HOTPLUG,TRAN,FSTYPE,LABEL,UUID,PARTLABEL,PARTUUID,SIZE,RO," + places
        try:
            asked = subprocess.run(["lsblk", "-J", "-b", "-o", columns], capture_output=True, text=True, timeout=20, check=False)   # noqa: S607
            if asked.returncode == 0:
                return json.loads(asked.stdout).get("blockdevices", [])
        except (OSError, subprocess.TimeoutExpired, ValueError):
            pass
    return []


def every(device):
    """A disk and everything on it."""
    yield device
    for child in device.get("children") or []:
        yield from every(child)


def room(path):
    try:
        s = os.statvfs(path)
        return s.f_blocks * s.f_frsize, s.f_bavail * s.f_frsize
    except OSError:
        return 0, 0


def own_number(path):
    try:
        return os.statvfs(path).f_fsid
    except OSError:
        return 0


def device_of(path):
    """The device number a folder is on, as "8:1"; "" if it is not there."""
    try:
        number = os.stat(path).st_dev
        return f"{os.major(number)}:{os.minor(number)}"
    except OSError:
        return ""


def find(folder, own, table=None, devices=None, fixed=None):
    """The drives there are now. own: folders of the box itself (its content, its state)."""
    fixed = listed_disks() if fixed is None else fixed
    table = mounts() if table is None else table
    devices = disks() if devices is None else devices
    ours = {device_of(p) for p in own} - {""}
    found, seen = [], set()

    def add(number, at, kind, read_only, label, size, device=""):
        if (device or at) in seen or len(found) >= 20 or not at.isprintable():
            return
        seen.add(device or at)
        total, free = room(at) if at else (size, None)
        # Below the folder there is no device to go by: the file system's own number and its size tell one drive from another.
        found.append({"id": drive_id(number, at, device, label, size or (total, own_number(at))),
                      "label": plain(label) or plain(os.path.basename(at or device)), "kind": kind,
                      "size": total or size, "free": free, "at": at, "device": device, "read_only": read_only})

    # Mounted below the folder the owner named: of any kind, a share on the network too. The last mount at a place is the one seen.
    if folder:
        base = folder.rstrip("/") + "/"
        for number, at, kind, read_only in {m[1]: m for m in table}.values():
            if at.startswith(base) and kind != "autofs" and number not in ours:
                add(number, at, kind, read_only, os.path.basename(at), 0)
    in_use = {}
    for number, at, _, read_only in table:
        in_use.setdefault(number, []).append((at, read_only))
    for disk in devices:
        parts = list(every(disk))
        if disk.get("type") != "disk" or not (disk.get("tran") == "usb" or disk.get("rm") or disk.get("hotplug")) or \
                any(belongs_here(p, ours, in_use, fixed) for p in parts):
            continue
        for p in parts:
            if p.get("type") not in ("part", "disk") or p.get("fstype") not in KINDS or not str(p.get("path", "")).startswith("/dev/"):
                continue
            at, read_only = in_use.get(p.get("maj:min"), [("", False)])[0]
            if any(f["at"] and f["at"] == at for f in found):
                continue
            add(p.get("uuid") or p.get("maj:min"), at, p["fstype"], bool(p.get("ro")) or read_only, p.get("label"),
                int(p.get("size") or 0), p["path"])
    return found


def belongs_here(part, ours, in_use, fixed):
    """Does this partition say that its disk is the computer's own, and not one somebody plugged in to copy with?
    One such partition is enough: a free one beside it is then no drive either."""
    kind = part.get("fstype")
    if part.get("maj:min") in ours or (kind and kind not in KINDS | NOT_OURS):
        return True         # swap, LVM, RAID, encryption, btrfs, ZFS: what is on these is not seen by the device's number
    places = [at for at, _ in in_use.get(part.get("maj:min"), [])]
    places += [p for p in [part.get("mountpoint"), *(part.get("mountpoints") or [])] if p]
    if any(not p.startswith(MOUNTED_BY_PEOPLE) for p in places):
        return True
    return bool(fixed & {f"{key}={part.get(key.lower())}" for key in ("UUID", "LABEL", "PARTUUID", "PARTLABEL") if part.get(key.lower())}
                or part.get("path") in fixed)


def listed_disks(path="/etc/fstab"):
    """The disks the computer is set up to mount by itself ("UUID=...", "/dev/sda1"): its own, also while not mounted."""
    found = set()
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                what = spelled_out((line.split() or ["#"])[0]).replace('"', "")
                if what.startswith("/dev/"):
                    folder, name = os.path.split(what)          # /dev/disk/by-uuid/..., by-label, by-partuuid, by-partlabel
                    found |= {what, os.path.realpath(what), os.path.basename(folder).removeprefix("by-").upper() + "=" + name}
                elif "=" in what:
                    found.add(what)
    except OSError:
        pass
    return found


def is_plain(path):
    return os.path.isfile(path) and not os.path.islink(path)


def lines_of(path):
    """The lines of a small list on a drive. The drive may be hostile: no link is followed, and nothing but a plain file is
    read (opening a pipe would wait for ever)."""
    try:
        if os.path.islink(os.path.dirname(path)):
            return []
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY)
        try:
            return os.read(fd, 40000).decode("utf-8", "replace").split("\n") if stat.S_ISREG(os.fstat(fd).st_mode) else []
        finally:
            os.close(fd)
    except OSError:
        return []


def names(folder):
    try:
        return [] if os.path.islink(folder) else sorted(os.listdir(folder))[:MOST * 4]
    except OSError:
        return []


def read(drive, content):
    """What the import would find on the drive (cmd_import in install.sh decides; this only shows it beforehand)."""
    base = os.path.join(drive, "far-edge")
    if not os.path.isdir(base) or os.path.islink(base):
        base = drive
    newest = {}
    for folder in (base, os.path.join(base, "zim")):
        for name in names(folder):
            path, m = os.path.join(folder, name), ZIM.fullmatch(name)
            if m and is_plain(path) and not os.path.exists(path + ".part") and m.group(2) > newest.get(m.group(1), ("",))[0]:
                newest[m.group(1)] = (m.group(2), name, os.path.getsize(path))
    here = {}
    for name in names(content):
        path, m = os.path.join(content, name), ZIM.fullmatch(name)
        if m and is_plain(path) and not os.path.exists(path + ".part"):
            here[m.group(1)] = max(here.get(m.group(1), ""), m.group(2))
    rows = []
    for prefix, (date, name, size) in sorted(newest.items()):
        have = here.get(prefix, "")
        rows.append({"name": prefix, "file": name, "size": size, "date": date,
                     "here": "no" if not have else "same" if have == date else "newer" if have > date else "older"})
    listed = {w[0]: w[1:3] for w in (line.split() for line in lines_of(os.path.join(content, "maps", "areas"))) if w}
    for line in lines_of(os.path.join(base, "maps", "areas")):
        area = (line.split() or [""])[0]
        path, stored = os.path.join(base, "maps", area + ".pmtiles"), os.path.join(content, "maps", area + ".pmtiles")
        if not AREA.fullmatch(area) or not is_plain(path):
            continue
        made = os.path.getmtime(path)
        have = os.path.getmtime(stored) if is_plain(stored) else None
        rows.append({"name": "maps/" + area, "file": area + ".pmtiles", "size": os.path.getsize(path), "date": "",
                     # (FAT keeps time in steps of two seconds.) "other": the box has another area of that name, which stays.
                     "here": "other" if listed.get(area, line.split()[1:3]) != line.split()[1:3] else "no" if have is None
                     else "older" if made > have + 2 else "newer" if have > made + 2 else "same"})
    return rows[:MOST]


def run(*command):
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=60, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def tidy():
    """Unmount what an earlier copy left mounted when it was cut off. (The caller holds the lock: nothing is using it now.)"""
    for _, at, _, _ in mounts():
        if at.startswith(MOUNTS + "/"):
            run("umount", at)


def mount(drive, write):
    """Mounts it under MOUNTS and returns the folder, or "" if that does not work. Nothing on a drive is ever run,
    and to read one, nothing is written to it: not even to finish what a computer it was pulled out of had begun."""
    at = os.path.join(MOUNTS, drive["id"])
    os.makedirs(at, exist_ok=True)
    options = ["rw" if write else "ro", "nodev", "nosuid", "noexec"]
    if drive["kind"].startswith("ext"):
        options.append("errors=remount-ro")         # a damaged one can ask for the whole computer to be stopped
    if not write and drive["kind"] in ("ext3", "ext4"):
        options.append("noload")
    kind = "ntfs3" if drive["kind"] == "ntfs" else drive["kind"]
    for more in (["nosymfollow"], []):              # links on it lead nowhere, where the system knows this option
        if run("mount", "-t", kind, "-o", ",".join(options + more), drive["device"], at):
            return at
    return ""


def look(folder, content, own):
    tidy()
    found = find(folder, [content, *own])
    try:
        for d in found:
            at = d["at"] or mount(d, write=False)
            d["opens"], d["items"] = bool(at), read(at, content) if at else []
            if at and not d["at"]:
                d["size"], d["free"] = room(at)
                run("umount", at)
    finally:
        tidy()              # however this ends, nothing stays mounted
    # Docker shows a container only the drives it was given: the page says so when there are none.
    waits = os.path.exists("/.dockerenv") and not os.path.isdir(folder or "/nowhere")
    return {"looked": int(time.time()), "given": not waits, "drives": found}


def told(found):
    """The drives in words, for somebody at a terminal."""
    for d in found:
        new = sum(1 for i in d["items"] if i["here"] in ("no", "older"))
        size, free = (f"{n / 1e9:.1f} GB" if n else "?" for n in (d["size"], d["free"]))
        yield f'{d["id"]}  {d["label"]}  ({d["kind"]}, {size}, {free} free)' + \
            (f': {len(d["items"])} collections and maps, {new} new for this box' if d["opens"] else ": could not be opened")
    yield "No drive was found." if not found else "1 drive found." if len(found) == 1 else f"{len(found)} drives found."


def stopped(*_):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)       # once is enough: what follows is the tidying up
    raise SystemExit(143)


def main(arguments):
    if arguments[:1] == ["tell"] and len(arguments) == 2:
        with open(arguments[1], encoding="utf-8") as f:
            print("\n".join(told(json.load(f)["drives"])))
    elif arguments == ["tidy"]:
        tidy()
        return 1 if any(m[1].startswith(MOUNTS + "/") for m in mounts()) else 0
    elif len(arguments) >= 3 and arguments[0] == "look":
        print(json.dumps(look(arguments[1], arguments[2], arguments[3:])))
    elif len(arguments) >= 5 and arguments[0] == "open" and arguments[2] in ("ro", "rw"):
        tidy()
        wanted = [d for d in find(arguments[3], arguments[4:]) if d["id"] == arguments[1]]
        if not wanted:
            print("That drive is not there any more. Look for drives again.", file=sys.stderr)
            return 1
        write = arguments[2] == "rw"
        if write and wanted[0]["read_only"]:
            print("That drive can only be read. Is its lock switch on?", file=sys.stderr)
            return 1
        handed_over = False
        try:
            at = wanted[0]["at"] or mount(wanted[0], write)
            if not at:
                print("That drive could not be opened. Check it on a computer, or format it as exFAT.", file=sys.stderr)
                return 1
            print(at, wanted[0]["label"], "theirs" if wanted[0]["at"] else "ours", sep="\n", flush=True)
            handed_over = True
        finally:
            if not handed_over:
                tidy()
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    if signal.getsignal(signal.SIGTERM) != signal.SIG_IGN:      # ignored on purpose while a copy is being finished
        signal.signal(signal.SIGTERM, stopped)
    sys.exit(main(sys.argv[1:]))
