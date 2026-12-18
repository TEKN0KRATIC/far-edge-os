# Far Edge OS

The software for a Far Edge box. It turns a Raspberry Pi into an offline knowledge server: a Wi-Fi hotspot that
serves Wikipedia and other reference collections with [Kiwix](https://kiwix.org/),
no internet needed.

- `build-prepper-box.sh`: the installer and the `prepperbox` command (bash)
- `admin/`: the web update page (`admin.py`, a Python standard-library server; `index.html`; and `hash_password.py`, which turns the admin password into its stored form)
- `Dockerfile`, `docker-compose.yml`, `sim/`: a Docker simulator that runs the real script without any hardware
- `tests/`: unit tests for the update page

## Install

On a Raspberry Pi running Raspberry Pi OS Lite (64-bit), Bookworm or later,
connected by **Ethernet**, with your content drive mounted at `/srv/zim`:

Download the latest release archive from the [releases page](https://github.com/TEKN0KRATIC/far-edge-os/releases), check it against `SHA256SUMS` (`shasum -a 256 -c SHA256SUMS` on a Mac), copy it to the Pi and unpack it (the installer needs the `admin/` folder and `VERSION` next to it), then:

```bash
sha256sum -c SHA256SUMS            # on the machine you downloaded to
tar xzf far-edge-os-*.tar.gz && cd far-edge-os-*/
sudo SSID=PrepperBox WIFI_PASS='choose-a-long-passphrase' bash ./build-prepper-box.sh
```

Then join the Wi-Fi network from a phone and open `http://box.lan` (or `http://10.42.0.1`).

To change a setting later, run the installer again with just that setting, for example `sudo SSID=NewName SKIP_DOWNLOAD=1 prepperbox install`. Anything you don't pass keeps its current value, including the Wi-Fi password.

| Variable | Default | Meaning |
|---|---|---|
| `SSID` | `PrepperBox` | Hotspot name |
| `WIFI_PASS` | generated | WPA2 password, 8 to 63 characters. If you don't set one, a first install generates one and shows it; a re-run keeps the current one. |
| `ZIM_DIR` | `/srv/zim` | Where content is stored |
| `ALIAS` | `box.lan` | Name clients type in a browser |
| `WIFI_COUNTRY` | `US` | Wi-Fi regulatory domain |
| `ADMIN_PASS` | random, printed once | Password for the update page's buttons (min 8 characters) |
| `ADMIN_PORT` | `8080` | Port of the update page |
| `SKIP_VERIFY=1` | unset | Skip checksum verification, for this run only |
| `KIWIX_BASE` | Kiwix's server | Download from an https mirror instead; remembered for later updates |
| `SKIP_DOWNLOAD=1` | unset | Only (re)configure services; no downloads |
| `FORCE=1` | unset | Continue despite a failed safety check (connected over `wlan0`, unknown OS, no `wlan0`) |

The default content list (`ZIMS` near the top of the script) totals roughly
130 GB. Edit it before installing if your drive is smaller.

## Updating content

**In a browser:** open `http://box.lan:8080` from a device on the hotspot. The page
shows what is updating, progress, when each file was downloaded, and a dated
activity log, with **Update now**, **Pause** and **Resume** buttons. Viewing is open;
the buttons ask for the admin password (`ADMIN_PASS`, or the random one the
installer prints once).

**From a terminal:** the installer copies itself to `/usr/local/lib/prepperbox/` and links it as `/usr/local/sbin/prepperbox`.

```bash
sudo prepperbox update   # update content in the background
prepperbox status        # what is updating, progress, and when each file was downloaded
sudo prepperbox pause    # stop, keeping the partial download
sudo prepperbox resume   # continue from where it stopped (also after a power cut)
prepperbox log           # dated history of every update
prepperbox doctor        # health check: services, ports, library, hotspot, last update
sudo prepperbox wifi     # show the hotspot name and password
```

## What the installer protects against

- **Unsupported systems, missing tools, no Wi-Fi adapter:** reported before anything changes (`FORCE=1` overrides).
- **No internet:** checked before packages or content are fetched, with a clear message.
- **Dropped connections:** downloads retry; an interrupted one continues where it stopped on the next update, and the other titles still get processed.
- **Corrupt downloads:** every file is checked against the SHA-256 checksum published beside it. A file that does not match is deleted and the previous edition is kept. If the checksum cannot be fetched, the file stays marked incomplete and is checked next time. This catches damaged or truncated downloads; because the checksum comes from the same server as the file, it is not protection against a malicious server.
- **Full disks:** a download that would not fit is skipped, and the message says what to free. The old edition is kept until the new one is verified, so both must fit at once. If the server does not report a size, the check cannot run and a warning says so.
- **Two runs at once:** a lock allows one install or update at a time. A lock left by a crash or power cut is detected and cleared.
- **Failed steps:** the error names the line and command, and re-running the same command is safe. Messages and package-manager output are in `/var/log/prepperbox-install.log`; background update errors are in `/var/lib/prepperbox/run.log`.
- **Silent breakage:** the install ends with the same health check as `prepperbox doctor`, which also fails if the last update skipped or lost anything.
- **A half-written catalogue:** the library index is built beside the live one and swapped in.

Verifying a very large file takes several minutes and shows no progress; pausing during it starts the check again on resume.

State lives in `/var/lib/prepperbox`, history in `/var/log/prepperbox-updates.log`,
saved settings in `/etc/prepperbox.conf`.

## Try it without a Pi

```bash
docker compose up --build
# library:     http://localhost:8480
# update page: http://localhost:8481   (admin password: simulated-admin)
```

See [`sim/README.md`](sim/README.md) for what is real and what is simulated.

## Status

Tested end to end in the Docker simulator (install, re-run, update, pause,
resume from both the command line and the update page, checksum verification,
locking, and recovery from a corrupt download, an unreachable server and a stopped service, old-edition cleanup, input validation). **Not yet verified on physical
Raspberry Pi hardware**; hotspot behaviour in particular can only be confirmed
on a real board. Reports from real hardware are welcome in the issue tracker.

## Development

```bash
scripts/check.sh            # bash syntax, shellcheck, Python lint, unit tests
docker compose up --build   # full run in the simulator
tests/sim-failures.sh       # break things on purpose in the simulator (see the file header)
```

Work happens on branches and lands through reviewed pull requests.

## How it is locked down

- The library folder and its files belong to root and are read-only to the web server's user, so a compromised server cannot alter files that root-run updates write. This is enforced before every update writes anything, which also repairs boxes installed by older versions. Symbolic links in the folder are removed, and anything that is not an ordinary file is never written to. On filesystems that cannot record owners (exFAT, FAT), mount the drive so that root owns it.
- The update page runs as an unprivileged user and may run exactly three commands as root (`update`, `pause`, `resume`).
- The admin password is stored as a slow salted hash (PBKDF2, 600,000 rounds) whenever it is set. A box upgraded from an older version keeps its old, weaker hash until you set the password again; the installer tells you.
- At most five passwords are checked per minute, counted across all connections and before each check starts. After that the buttons are locked for everyone, including the right password, until the minute passes. Status stays readable, and `sudo prepperbox update|pause|resume` on the box itself always works.
- A generated admin password has 16 random characters (shown in four groups); a generated Wi-Fi password has 12.

## Safety

The update page and the library are plain HTTP. Everyone on the hotspot shares one Wi-Fi password, so someone on the network who captures traffic could read the admin password when you use the page's buttons. Use an admin password you use nowhere else.


The script runs as root and reconfigures networking. Run it only on a Pi
dedicated to this job. It comes with no warranty (see `LICENSE`).

## License

MIT. The content collections the script downloads are separate works with
their own licences, published by their respective projects.

## Versions and releases

`VERSION` holds the version (semantic versioning). `prepperbox version`, `prepperbox status` and the update page all report the version that is installed. Changes are listed in [CHANGELOG.md](CHANGELOG.md).

**Upgrading a box:** download the new release and run its installer, the same command as a first install. Settings and the Wi-Fi password are kept. (`prepperbox install` re-runs the copy already on the box, so it does not upgrade.)

**Which file to download:** on the releases page, take `far-edge-os-<version>.tar.gz` and `SHA256SUMS` from the attached files. GitHub also offers a "Source code" archive of its own; that one has different bytes and will not match the checksum.

To cut a release:

1. Set the new number in `VERSION`, add a `## <version> (<date>)` section to `CHANGELOG.md`, merge.
2. Tag that commit: `git tag -a v$(cat VERSION) -m "Far Edge OS $(cat VERSION)" && git push origin v$(cat VERSION)`.
3. `scripts/release.sh` builds `dist/far-edge-os-<version>.tar.gz` and `dist/SHA256SUMS`. Everything is read from the tag, not the working tree. It refuses to run if the tag is missing, its `VERSION` differs, or the changelog has no section for it.
4. `scripts/release.sh --publish` also creates the GitHub release with both files attached.

The archive is `git archive` of the tag with fixed settings, so rebuilding from the same tag gives the same files. The published checksum covers the compressed file; a different gzip program can compress the same files to different bytes, so compare contents (`tar xzf` both and `diff -r`) if a rebuilt checksum differs.

Names inside the release (`build-prepper-box.sh`, the `prepperbox` command, the default `PrepperBox` Wi-Fi name) predate the Far Edge name and are kept for now so existing boxes keep working.

The simulator (`Dockerfile`, `docker-compose.yml`, `sim/`) and the tests are in the repository, not in the release archive.
