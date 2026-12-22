#!/usr/bin/env python3
"""The machine's own health: power, heat, storage, memory. Read from the kernel's files, with no root.

Used by the Manage page (admin.py) and by "faredge doctor", which runs this file. What a machine
does not report is left out, so this works in a container and on machines that are not a Raspberry Pi.
Each line is {"id", "level", "label", "text", "advice"}. "bad" is kept for a drive that no longer takes
writes, or cannot be read: the only thing here that makes "faredge doctor" fail. "warn" is worth acting on; the box still works.
"""
import errno
import glob
import os
import re
import sys
import tempfile
import threading
import time

SYS = os.environ.get("FAREDGE_SYS", "/sys")            # overridden by the tests
PROC = os.environ.get("FAREDGE_PROC", "/proc")
HOT = 80            # degrees C: a Raspberry Pi starts to slow itself down here
WATCH_EVERY = 2     # seconds: how often the kernel itself looks at the supply voltage
WRITABLE = ("ext4", "ext3", "ext2", "xfs", "btrfs", "f2fs", "vfat", "exfat")      # a DVD or a squashfs is meant to be read-only
CPU_SENSORS = ("cpu_thermal", "coretemp", "k10temp", "zenpower", "cpu-thermal", "x86_pkg_temp")
LOW_VOLTAGE = {"last": None}        # when the running console last saw it (time.monotonic); "faredge doctor" sees only the present


def text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def number(path):
    value = text(path)
    return int(value) if re.fullmatch(r"-?\d{1,18}", value) else None


def size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def ago(seconds):
    for length, name in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= length:
            n = int(seconds // length)
            return f"{n} {name}{'' if n == 1 else 's'}"
    return "less than a minute"


def sensors(name):
    """The folders of the kernel's sensors with this name."""
    return [os.path.dirname(p) for p in sorted(glob.glob(os.path.join(SYS, "class/hwmon/hwmon*/name"))) if text(p) == name]


def line(what, level, label, said, advice=""):
    return {"id": what, "level": level, "label": label, "text": said, "advice": advice}


def low_voltage():
    """True or False on a Raspberry Pi, None on a machine that does not say."""
    found = [v for v in (number(os.path.join(d, "in0_lcrit_alarm")) for d in sensors("rpi_volt")) if v is not None]
    return any(found) if found else None


def watch():
    """Dips are short, so they are looked for all the time, not only while someone has the page open."""
    while True:
        now = low_voltage()
        if now:
            LOW_VOLTAGE["last"] = time.monotonic()
        time.sleep(60 if now is None else WATCH_EVERY)       # not a Raspberry Pi, or its sensor is not there yet


def start_watch():
    threading.Thread(target=watch, daemon=True).start()


def power():
    now = low_voltage()
    if now is None:
        return None
    advice = ("Use a supply made for this board (27 W for a Raspberry Pi 5) and a short, good cable. "
              "Low voltage causes crashes and damaged files.")
    if now:
        return line("power", "warn", "Power", "The supply voltage is too low right now.", advice)
    if LOW_VOLTAGE["last"] is not None:
        return line("power", "warn", "Power", f"The supply voltage was too low {ago(time.monotonic() - LOW_VOLTAGE['last'])} ago.", advice)
    return line("power", "ok", "Power", "The supply voltage is good.")


def heat():
    files = [p for name in CPU_SENSORS for d in sensors(name) for p in glob.glob(os.path.join(d, "temp*_input"))]
    files += [os.path.join(os.path.dirname(p), "temp") for p in glob.glob(os.path.join(SYS, "class/thermal/thermal_zone*/type"))
              if text(p) in CPU_SENSORS]
    found = [v / 1000 for v in map(number, files) if v is not None and -40000 < v < 150000]
    if not found:
        return None
    hottest, fan = max(found), ""
    speeds = [v for v in (number(os.path.join(d, "fan1_input")) for d in sensors("pwmfan")) if v is not None]
    if speeds:
        fan = f", the fan is running ({max(speeds)} turns a minute)" if max(speeds) else ", the fan is off"
    said = f"The processor is at {hottest:.0f} \u00b0C{fan}."
    if hottest >= HOT:
        return line("heat", "warn", "Heat", said, "It may slow itself down when this hot. Give it air, or fit a fan or a cooler.")
    return line("heat", "ok", "Heat", said)


def mount_of(path):
    """(device number, file system, whether the file system itself takes writes) for the drive a folder is on."""
    # emergency_ro and shutdown are how newer kernels show a file system that gave up after an error: it still says "rw".
    path, best = os.path.realpath(path), None
    for row in text(os.path.join(PROC, "self/mountinfo")).split("\n"):
        left, _, right = row.partition(" - ")
        a, b = left.split(), right.split()
        if len(a) < 6 or len(b) < 3:
            continue
        where = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), a[4])
        if path == where or path.startswith(where.rstrip("/") + "/"):
            if best is None or len(where) >= len(best[0]):        # of two on the same place, the later one is on top
                # The last field is the file system's own state. The mount's options are not looked at:
                # a service can be shown a healthy drive as read-only for its protection.
                best = (where, a[2], b[0], not {"ro", "emergency_ro", "shutdown"} & set(b[2].split(",")))
    return best[1:] if best else None


def kind_of(device):
    """What the drive is, in words, from where the kernel keeps it; "" where that is not plain (a network or layered one)."""
    real = os.path.realpath(os.path.join(SYS, "dev/block", device))
    if "/mmcblk" in real:
        return "SD card"
    if "/nvme" in real:
        return "NVMe drive"
    if "/usb" in real:
        return "USB drive"
    return "drive" if re.search(r"/sd[a-z]", real) else ""


def broken(folder):
    """True if a small file cannot be written because the drive refuses it. Some kernels say nowhere else that a file system
    gave up after an error. Not being allowed to write here, or a full drive, says nothing about the drive."""
    try:
        with tempfile.TemporaryFile(dir=folder) as f:
            f.write(b"x")
            f.flush()
            os.fsync(f.fileno())
    except OSError as err:
        return err.errno in (errno.EIO, errno.ENODEV, errno.ENXIO, getattr(errno, "ESHUTDOWN", errno.EIO), errno.EUCLEAN)
    return False


def storage(folder, what, label, probe=False):
    try:
        room = os.statvfs(folder)
        os.listdir(folder)          # the size is still answered for a drive that has gone
    except OSError:
        return line(what, "bad", label, "The drive cannot be read.", "Check that it is connected, then restart the box.")
    mount = mount_of(folder)
    kind = kind_of(mount[0]) if mount else ""
    free, total = room.f_bavail * room.f_frsize, room.f_blocks * room.f_frsize
    said = f"{size(free)} free of {size(total)}" + (f" on {'an' if kind[0] in 'NS' else 'a'} {kind}" if kind else "") + "."
    if (mount and mount[1] in WRITABLE and not mount[2]) or (probe and broken(folder)):
        return line(what, "bad", label, "The drive no longer takes writes. " + said,
                    "This is how a failing drive or card often starts. Copy what matters off it, then replace it.")
    name = os.path.basename(os.path.realpath(os.path.join(SYS, "dev/block", mount[0]))) if mount else ""
    errors = number(os.path.join(SYS, "fs/ext4", name, "errors_count")) if name else None
    if errors:
        return line(what, "warn", label, f"{said} Its file system has recorded {errors} error{'' if errors == 1 else 's'}.",
                    "Copy what matters off it, then have the drive checked (fsck) with the box off.")
    if free < 2 * 1024 ** 3:
        return line(what, "warn", label, said, "Nearly full. Remove a collection or a map you do not need.")
    return line(what, "ok", label, said)


def memory():
    found = dict(re.findall(r"(?m)^(MemTotal|MemAvailable):\s+(\d+) kB$", text(os.path.join(PROC, "meminfo"))))
    if len(found) < 2:
        return None
    free, total = int(found["MemAvailable"]) * 1024, int(found["MemTotal"]) * 1024
    said = f"{size(free)} of {size(total)} is available."
    if free < 300 * 1024 ** 2:
        return line("memory", "warn", "Memory", said, "Very little is left. A smaller language model for Ask helps most.")
    return line("memory", "ok", "Memory", said)


def uptime():
    value = re.match(r"\d+", text(os.path.join(PROC, "uptime")))
    return line("uptime", "ok", "Running", f"For {ago(int(value[0]))}.") if value else None


def report(folder, probe=False):
    """Every line this machine can give. folder: where the collections are kept, "" for none. probe: also try to write there,
    which only root may do (the web app's user may not, and goes by what the kernel has recorded)."""
    lines = [power(), heat()]
    if folder:
        lines.append(storage(folder, "content", "Content drive", probe))
    try:
        apart = not folder or os.stat(folder).st_dev != os.stat("/").st_dev
    except OSError:
        apart = True
    mount = mount_of("/")
    if apart and not (mount and mount[1] == "overlay"):         # in a container "/" is a layer, not a drive of its own
        lines.append(storage("/", "system", "System drive"))
    lines += [memory(), uptime()]
    return [x for x in lines if x]


if __name__ == "__main__":          # for "faredge doctor"
    rows = report(sys.argv[1] if len(sys.argv) > 1 else "", probe=True)
    for row in rows:
        mark = {"ok": "\033[1;32mok\033[0m   ", "warn": "\033[1;33mWARN\033[0m ", "bad": "\033[1;31mFAIL\033[0m "}[row["level"]]
        print(f"  {mark} {row['label']}: {row['text']}" + (f" {row['advice']}" if row["advice"] else ""))
    sys.exit(any(row["level"] == "bad" for row in rows))
