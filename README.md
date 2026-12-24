# Far Edge OS

A server for an offline library. It serves Wikipedia and other reference
collections with [Kiwix](https://kiwix.org/) to the devices on a network, over
HTTP and over HTTPS with its own certificate authority. Run it on a Raspberry Pi
as a Wi-Fi hotspot, on any Debian machine on a network you already have, or in a
container on your laptop to try it.

- `install.sh`: the installer and the `faredge` command (bash)
- `admin/`: the web app: the home page (`home.html`), the curated preparedness list (`curated.json`), the Manage page (`index.html`) and the server behind them (`admin.py`, Python standard library only)
- `ask/`, `maps/`, `files/`, `reader/`: the Ask page and its server, the map page, the Files page and its catalogue, and the look of the PDF reader
- `brand/`: the logo files, unchanged from the brand's own
- `docker-compose.yml`: the whole stack in containers, started with `docker compose up`
- `Dockerfile`, `sim/`: the container image, with stand-ins for systemd and Wi-Fi
- `docker-compose.sim.yml`: a simulated Raspberry Pi hotspot box, for development and the failure tests
- `tests/`: unit tests, and the failure tests that run in the simulator

## Ways to run it

| | Reached over | Content | Start with |
|---|---|---|---|
| **Try it on your computer** | your computer and your network (`BIND=127.0.0.1`: this computer only) | samples to start with; the Ask page and its model server included | `docker compose up --build` |
| **Server on a network you have** | wired network, no hotspot | your choice | `sudo HOTSPOT=0 CONTENT=sample bash ./install.sh` |
| **Raspberry Pi hotspot** | its own Wi-Fi, plus any network it is plugged into | samples to start with; choose more under **Add content**, or `CONTENT=full` | `sudo SSID=... bash ./install.sh` |

Three settings decide the shape:

- `HOTSPOT`: `1` makes the machine a Wi-Fi hotspot, `0` serves only the network it is on, `auto` (default) makes a hotspot only where there is a `wlan0` adapter.
- `CONTENT`: `sample` (default: three small collections, about 50 MB together), `full` (about 130 GB, downloaded during the install), or `proxy` (store nothing; fetch pages from `UPSTREAM` when asked for). Nothing large is downloaded unless you ask for it: start with the samples and choose more under **Add content** on the home page. `CONTENT_LIST="dir/prefix dir/prefix"` gives your own list of titles from [download.kiwix.org/zim](https://download.kiwix.org/zim/).
- `TLS`: `internal` (default), `custom`, or `off`. See HTTPS below.

### In a container

```bash
docker compose up --build
# home page:  http://localhost:8480        https://localhost:8444
# Manage:     https://localhost:8444/admin/
# trust:      http://localhost:8480/trust
```

For other devices on your network to use HTTPS, tell it the names or addresses they will use for your computer, so the certificate covers them: `TLS_NAMES="192.168.1.20 mybox.local" TLS_DEFAULT=192.168.1.20 docker compose up` (or put them in `.env`; see `.env.example`). `TLS_DEFAULT` is the one to answer as when a device types the IP address: browsers send no name with an IP address, and inside a container the server cannot see which address was used. The file's header lists the other settings. The container runs the real installer with a small stand-in for systemd; it is for trying things out and for a home or lab network, not for the public internet. By default it listens on every network your computer is on (`BIND=127.0.0.1` restricts it to the computer itself), and a restart serves what is already downloaded without needing the internet.

### Proxy mode

`CONTENT=proxy` stores nothing. Requests for the library are passed to `UPSTREAM`, by default Kiwix's public library. That library asks each visitor to confirm they are a person once a week, so you will see its confirmation page first; it is a shared public service, so use it for light testing only. To proxy your own library, point `UPSTREAM` at any `kiwix-serve` reachable over HTTPS, for example another Far Edge box.

## Ask the library (optional)

`ASK=1` adds a page at `/ask/` where a small language model, running locally, answers questions from the stored collections, shows the passages it used and takes follow-up questions. It needs an Ollama-compatible model server, which this installer does not install: `docker compose up` starts one alongside and turns the page on; elsewhere, set `ASK_SERVER`. `ASK_MODEL` (default `lfm3`, about 1 GB) is downloaded by the model server on first start, with a 45 MB one that sorts passages.

```bash
docker compose up --build        # the Ask page is on; ASK=0 turns it off and downloads no model
```

It is new and lightly tested: read [ask/README.md](ask/README.md) for how it works, what has been measured and what has not. It can be wrong, which is why every answer comes with the passages it was drawn from.

## HTTPS and the certificate authority

A reverse proxy ([Caddy](https://caddyserver.com/)) is the only thing that listens on the network. The library server and the web app listen on the machine itself.

- **`TLS=internal`** (default). On first start the box creates its own certificate authority and issues itself a certificate covering every name and address it is reached by (plus `TLS_NAMES`). The CA's private key is readable only by the proxy's own user and never leaves the box. The root certificate is published at `http://<box>/ca.crt`, with instructions at `http://<box>/trust`.
  - `sudo faredge ca` prints the certificate's SHA-256 fingerprint. Compare it with what your device shows before trusting it.
  - Trusting it is a real decision: the device will then accept a certificate for any website if it was signed with this box's key, so whoever holds that key (anyone who takes the box or its storage, or the container's `ca` volume) could impersonate other sites to that device. Trust it only on devices you own, for a box you control. `TLS=custom` with a certificate from a name-constrained CA of your own avoids this.
  - Certificates are issued for the names and addresses known when the installer runs, plus `TLS_NAMES`. If the machine's address changes, run the installer again, or give it a fixed address on your router.
  - The box needs a roughly correct clock: its own certificates are short-lived and renewed automatically, and a Raspberry Pi forgets the time when it is switched off, unless a battery is fitted to its clock. The box never starts earlier than when it was last on. If it has no internet to ask, its home page (over plain `http://`) offers to use the visitor's device's time, and makes its certificates again if they do not fit the new time. `faredge clock` says what it knows. Anyone on the network can do this, but only while the box has not confirmed the time, and never to before a time it knew to be right. Starting after a long power-off has only been tested in parts, not on a real board.
  - The CA is kept across re-installs. In a container it lives in the `ca` volume.
- **`TLS=custom`** with `TLS_CERT=/path/fullchain.pem TLS_KEY=/path/key.pem` uses a certificate you supply, for example from your own CA. Not with `docker compose`, which does not pass these on.
- **`TLS=off`** serves plain HTTP only.

Everything works over plain HTTP as well, so a device that has not trusted the CA can still use the box. `/admin/` is sent to HTTPS when TLS is on. That is not a protection: the same pages and actions, removal included, can also be reached over plain HTTP.

## Install on a Raspberry Pi or a Debian machine

On a Raspberry Pi running Raspberry Pi OS Lite (64-bit), Bookworm or later,
connected by **Ethernet**, with your content drive mounted at `/srv/zim`:

Download the latest release archive from the [releases page](https://github.com/TEKN0KRATIC/far-edge-os/releases), check it against `SHA256SUMS` (`shasum -a 256 -c SHA256SUMS` on a Mac), copy it to the Pi and unpack it (the installer needs the folders and files that come with it), then:

```bash
sha256sum -c SHA256SUMS            # on the machine you downloaded to
tar xzf far-edge-os-*.tar.gz && cd far-edge-os-*/
sudo SSID=FarEdge WIFI_PASS='choose-a-long-passphrase' bash ./install.sh
```

With a hotspot: join the Wi-Fi network from a phone and open `http://box.lan` (or `http://10.42.0.1`). Without one: open the machine's address, or `http://<hostname>.local` where your network resolves `.local` names (Raspberry Pi OS announces its name; a plain Debian server needs `avahi-daemon`). The Manage page is at `/admin/`.

To change a setting later, run the installer again with just that setting, for example `sudo SSID=NewName SKIP_DOWNLOAD=1 faredge install`. Anything you don't pass keeps its current value, including the Wi-Fi password.

| Variable | Default | Meaning |
|---|---|---|
| `SSID` | `FarEdge` | Hotspot name |
| `WIFI_PASS` | generated | WPA2 password, 8 to 63 characters. If you don't set one, a first install generates one and shows it; a re-run keeps the current one. |
| `ZIM_DIR` | `/srv/zim` | Where content is stored |
| `ALIAS` | `box.lan` | Name clients type in a browser |
| `WIFI_COUNTRY` | `US` | Wi-Fi regulatory domain |
| `ADMIN_PORT` | `8080` | Old address of the Manage page; redirects to `/admin/` |
| `HOTSPOT` | `auto` | `1`, `0` or `auto` (see above) |
| `CONTENT` | `sample` | `sample`, `full` or `proxy` |
| `CONTENT_LIST` | unset | Your own list of titles, space-separated |
| `MAPS_DEFAULT` | `world` | `world` gives a new box a 45 MB map of the whole world; `none` leaves it out |
| `UPSTREAM` | Kiwix's public library | Proxy mode: the https library to fetch from |
| `TLS` | `internal` | `internal`, `custom` (with `TLS_CERT`, `TLS_KEY`) or `off` |
| `TLS_NAMES` | unset | Extra names or addresses the box answers to, and that the certificate covers |
| `TLS_DEFAULT` | unset | Behind port mapping or NAT: the name or address to answer as when a client connects by IP address |
| `ASK` | `0` | `1` adds the Ask page (needs stored content and a model server) |
| `ASK_SERVER` | `http://127.0.0.1:11434` | The Ollama-compatible model server the Ask page uses |
| `ASK_MODEL` | `lfm3` | The model the Ask page uses by default |
| `PUBLIC_HTTPS_PORT` | `443` | The HTTPS port as clients see it, when it is mapped to another port. With `docker compose` the default is `HTTPS_PORT` (8444); see `.env.example` for Tailscale and reverse proxies |
| `SKIP_VERIFY=1` | unset | Skip checksum verification, for this run only |
| `KIWIX_BASE` | Kiwix's server | Download from an https mirror instead; remembered for later updates |
| `SKIP_DOWNLOAD=1` | unset | Only (re)configure services; no downloads |
| `FORCE=1` | unset | Continue despite a failed safety check (connected over `wlan0`, unknown OS, `HOTSPOT=1` without `wlan0`) |

The default is the small sample set. `CONTENT=full` totals roughly 130 GB; give your own `CONTENT_LIST`, or pick collections under **Add content**, for anything in between.

## Maps

`/maps/` is a full-screen map that works with no internet: jump to each stored area, find your own position (on HTTPS, from the device's own GPS), switch between light and dark, share a place by its address, and **search**: towns and cities worldwide (every place of 15,000 people or more, from GeoNames, about 34,000, a 2 MB list built when the box is installed and refreshed monthly by later installs), and everything with a name in your saved areas: streets, parks, schools, hospitals, rivers, small places. Words such as "hospital" find the nearest ones the saved map has; a less detailed map has fewer. The box reads the names from each saved map in the background, which takes about 20 seconds for a 300 MB map on a Raspberry Pi 5. An area saved as "towns and main roads" has no small streets to find; "streets and buildings" does. House numbers are not searched. All of it works with no internet. Which areas are stored is chosen under Manage, at `/admin/maps`. A new box starts with a map of the whole world down to the level of countries, regions and large towns (about 45 MB; `MAPS_DEFAULT=none` leaves it out). To keep more detail for an area, open **Manage > Map areas**, move the map there to the area, choose the detail (streets and buildings, towns and main roads, or regions and highways), and press **Check the size**: the box asks the map tool how big that area will be, without downloading it, and compares it with the free space. **Download this area** saves it and starts the download. A stored map does not change by itself: each shows the day it was downloaded, and **Refresh** fetches a newer one, while the old one stays in use until it has arrived (that needs room for both). Sizes measured on 2026-12-20: a city area such as Denver at street level is about 80 MB, a whole US state such as Colorado about 525 MB.

From the command line:

```bash
faredge maps list
sudo faredge maps add denver -105.3,39.5,-104.6,40.0 15     # name, west,south,east,north, detail (0-15)
sudo faredge maps refresh denver    # a newer map of the same area, with the next update
sudo faredge maps remove denver
sudo faredge update maps       # download the map areas now, without checking every collection
sudo faredge update
```

How it works: map data is OpenStreetMap, prepared by [Protomaps](https://protomaps.com/) as one world map that is rebuilt daily. The [pmtiles](https://github.com/protomaps/go-pmtiles) tool cuts an area out of the newest one and checks the result; the box stores each area as one file in `maps/` beside the collections (with the list of areas, so both travel with the drive) and serves it as it is. Pages are drawn in the visitor's browser by [MapLibre](https://maplibre.org/) with the Protomaps style, so the box itself does no drawing. The viewer, the style, its fonts and icons, and the tool are downloaded at install time, each pinned to a version and checked against a checksum in `install.sh`. A map download that is interrupted starts again from the beginning on the next update. Map data &copy; OpenStreetMap contributors, under the [Open Database License](https://www.openstreetmap.org/copyright).

## Your own files

Put PDFs, EPUB books, pictures and other documents in `files/` on the content drive (`$ZIM_DIR/files`), in any folders you like. The box looks every 30 seconds and lists them at `/files/`, with the maps and collections, by title, author, category and tags. The folder must be readable by everyone (`chmod a+rX`), and is owned by root on a new box; to add files without `sudo`, make it yours once: `sudo chown "$USER" /srv/zim/files`. With `docker compose`, copy files in with `docker compose cp manual.pdf server:/srv/zim/files/`. The box never changes, moves or renames them, so they stay usable by anything else that can read the drive.

What a file says about itself is used first (PDF and EPUB); otherwise its name is the title and its top folder the category. To correct or add to that, put a file with the same name plus `.json` beside it, for example `manual.pdf.json`:

```json
{"title": "Generator manual", "author": "Example Co", "category": "Power", "tags": ["generator", "repair"]}
```

`description`, `language` and `date` work too. The catalogue is kept as plain JSON in `/var/lib/faredge-files/catalog.json`, with paths relative to the content drive. **There are no private files:** anyone on the box's network can open everything in this folder. Ask reads the PDFs, EPUB books and text files among them.

PDFs open in a reader on the box itself ([PDF.js](https://mozilla.github.io/pdf.js/), Apache License 2.0), with search in the document, contents, thumbnails, zoom and print. It is downloaded when the box is installed, pinned to a version and checked against a checksum. With Ask on, the search on the Files page also looks inside every document Ask has read, and opens the page with your words marked. A PDF that is only pictures of pages can be read but not searched. To get the PDF itself, use the reader's download button, or add `?raw` to its address.

## Choosing content

**Add content** on the home page (`/`) lists collections chosen for preparedness, in groups: a small "Start here" set, medicine, water and food, repair, outdoor skills, radio, security and self-defence, and general reference (Wikipedia in three sizes). Each shows its size next to the free space on the box. **Add** (or **Add all** for a group) puts collections on the box's list and starts downloading them at once; an update already running picks them up. Below the groups, a search covers everything Kiwix publishes. **Remove**, on the Manage page (`/admin/`), takes a collection off the list and deletes its files. Nothing asks for a password. The search needs the internet; the last copy read is shown when there is none. The curated list is `admin/curated.json`.

The same from the command line:

```bash
faredge content list
sudo faredge content add wikipedia/wikipedia_en_all_mini
sudo faredge content remove wikipedia/wikipedia_en_all_mini
sudo faredge update
```

An entry is `<folder>/<file name without its date>` as found on [download.kiwix.org/zim](https://download.kiwix.org/zim/). The list is saved in the box's settings and in a `content-list` file beside the collections, so it survives a re-install or a re-created container and travels with the drive. A `CONTENT_LIST` given on the command line takes its place.

## Updating content

**In a browser:** open `https://<box>/admin/` (**Manage**) from a device on the
box's network. The **Downloads** section has one line per collection: queued, downloading (with how
much is done, the speed and the time left), verifying, downloaded, up to date,
paused, or failed with the reason. It also shows how much is still to download
against the free space. **Update now**, **Pause** and **Resume** act on the whole
update, and a failed line has **Retry**. Nothing asks for a password.

The page is a view of what the box has recorded, so it is the same after a
reload, a restart or a power cut. An update that was cut off, by a power cut or
by shutting the machine down, carries on by itself when the machine starts again
(`faredge-resume.service`, which first waits up to five minutes for the
network); one you paused stays paused. The amount still to download counts only
the collections whose size is known so far, and the page says when some are not. In a container, the record is kept in the `state` and
`logs` volumes.

The home page and **Manage** say when a collection has a newer edition than the
one stored. The box looks that up where it downloads from, about twice a day and
only while one of those pages is open; it downloads nothing until you say so.

Not there yet: pausing or cancelling one collection while others continue.
Collections download one at a time, in the order of the list.

**From a terminal:** the installer copies itself to `/usr/local/lib/faredge/` and links it as `/usr/local/sbin/faredge`.

```bash
sudo faredge update   # update content in the background
faredge status        # what is updating, progress, and when each file was downloaded
sudo faredge pause    # stop, keeping the partial download
sudo faredge resume   # continue from where it stopped (also after a power cut)
sudo faredge export /media/usb   # copy every collection and map on the box's lists to a drive (or name some: wikipedia/wikipedia_en_knots_maxi maps/world)
sudo faredge import /media/usb   # copy what is on a drive to this box, with no internet
sudo faredge drive look          # list the drives plugged in, each with its id; then: faredge drive import <id>, export <id>, or stop
faredge log           # dated history of every update
faredge doctor        # health check: services, ports, library, hotspot, last update, power, heat, drives
sudo faredge wifi     # show the hotspot name and password
faredge clock         # the box's time, and whether anything has confirmed it
```

## Filling a box from a USB drive

One box with a good connection can fill others, or keep a spare copy of itself. Plug the drive in, open **Manage > Copy by USB drive** and press **Look for drives**. The page shows what on the drive is new for this box, and what of this box can go on the drive; choose, and copy. The box mounts the drive itself, only for as long as it needs it, and says when you can unplug it. It offers USB and other removable drives formatted FAT32, exFAT, NTFS or ext4. Never offered: a disk with anything on it that the box runs from, keeps its content on or swaps to, that is listed in `/etc/fstab`, that is mounted anywhere but where a desktop mounts plugged-in drives (`/media`, `/run/media`), or that is encrypted or part of LVM, RAID, btrfs or ZFS.

Over SSH the same goes with `sudo faredge export <folder>` on the first box and `sudo faredge import <folder>` on the other, for a drive you have mounted.

- The drive gets a folder `far-edge` with the collections, the maps, their lists and `SHA256SUMS`. A second export adds only what is new, and removes the older edition it replaces from that folder.
- An import checks each file before it replaces anything, and keeps the old edition if the copy is damaged. It never replaces a newer edition with an older one. Collections join the box's list, so later updates include them. A map is replaced if the one on the drive was downloaded later.
- `.zim` files from elsewhere can be imported too: from the drive's top folder, or from the folder `far-edge` if the drive has one (then the top folder is not looked at). They are checked against the checksum inside the file. Updates do not replace them, because nothing says which folder of the download server they come from.
- FAT32 drives cannot hold files over 4 GB; use exFAT or ext4. Your own documents on the Files page are not copied yet.
- In Docker the box may not mount anything, so it sees only drives the computer has mounted below one folder. Everything mounted below that folder can be copied to and from, by anybody on the box's network, so choose one that holds only drives plugged in for this. Take the folder where your computer mounts them (`/media` on many desktops) and add it in a `docker-compose.override.yml`, then run `docker compose up -d` once. A drive plugged in later shows up by itself, if something on the computer mounts it: a desktop does, a computer that nobody is signed in to usually does not. Unmount the drive on the computer before you unplug it.

  ```yaml
  services:
    server:
      volumes:
        - /media:/drives:rslave
  ```

- The Manage page has no password, so anybody on the box's network can start a copy to a drive that is plugged in, or from it. What is copied is only what everybody can read on the box anyway, and what comes from a drive is checked as above.
- Mounting a drive by hand that you did not fill yourself? Read-only: `sudo mount -o ro,nodev,nosuid,noexec /dev/sda1 /mnt`.

## What the installer protects against

- **Unsupported systems, missing tools, no Wi-Fi adapter:** reported before anything changes (`FORCE=1` overrides).
- **No internet:** checked before packages or content are fetched, with a clear message.
- **Dropped connections:** downloads retry; an interrupted one continues where it stopped on the next update, and the other titles still get processed.
- **Corrupt downloads:** every file is checked against the SHA-256 checksum published beside it. A file that does not match is deleted and the previous edition is kept. If the checksum cannot be fetched, the file stays marked incomplete and is checked next time. This catches damaged or truncated downloads; because the checksum comes from the same server as the file, it is not protection against a malicious server.
- **Full disks:** a download that would not fit is skipped, and the message says what to free. The old edition is kept until the new one is verified, so both must fit at once. If the server does not report a size, the check cannot run and a warning says so.
- **Two runs at once:** a lock allows one install or update at a time. A lock left by a crash or power cut is detected and cleared.
- **Failed steps:** the error names the line and command, and re-running the same command is safe. Messages and package-manager output are in `/var/log/faredge-install.log`; background update errors are in `/var/lib/faredge/run.log`.
- **Silent breakage:** the install ends with the same health check as `faredge doctor`, which also fails if the last update skipped or lost anything.
- **A half-written catalogue:** the library index is built beside the live one and swapped in.

Verifying a very large file takes several minutes and shows no progress; pausing during it starts the check again on resume.

State lives in `/var/lib/faredge`, history in `/var/log/faredge-updates.log`,
saved settings in `/etc/faredge.conf`.

## The simulated hotspot box

`docker compose -f docker-compose.sim.yml up --build` runs the installer as a Raspberry Pi hotspot would, with stand-ins for systemd, NetworkManager and the Wi-Fi radio, plus a second container playing a phone on the hotspot. It exists for development and for `tests/sim-failures.sh`. See [`sim/README.md`](sim/README.md) for what is real and what is simulated.

## Status

Tested end to end in the Docker simulator (install, re-run, update, pause,
resume from both the command line and the web app, checksum verification,
locking, and recovery from a corrupt download, an unreachable server and a stopped service, old-edition cleanup, input validation).

On a **Raspberry Pi 5** with 16 GB it runs with `docker compose`: the
library, maps, files, downloads and Ask with its model server. **Not yet tried on
a real board:** installing straight onto Raspberry Pi OS, where the services run
under systemd, the Wi-Fi hotspot, and a Pi with 8 GB. Use a machine you can
reinstall for the first two. Reports from real hardware are welcome in the issue
tracker.

## Development

```bash
scripts/check.sh            # bash syntax, shellcheck, Python lint, unit tests
docker compose up --build                              # the whole stack, as the demo runs it
docker compose -f docker-compose.sim.yml up -d --build  # the simulated hotspot box, for the failure tests
tests/sim-failures.sh       # break things on purpose in the simulator (see the file header)
tests/sim-suite.sh          # the same tests on four fresh simulators at once: the quick way to run all of them
```

Work happens on branches and lands through reviewed pull requests.

## How it is locked down

- The library folder and its files belong to root and are read-only to the web server's user, so a compromised server cannot alter files that root-run updates write. This is enforced before every update writes anything, which also repairs boxes installed by older versions. Symbolic links in the folder are removed, and anything that is not an ordinary file is never written to. On filesystems that cannot record owners (exFAT, FAT), mount the drive so that root owns it.
- Only the proxy listens on the network. The library server and the web app listen on the machine itself. `/admin/` is sent to HTTPS when TLS is on; the same actions are also accepted over plain HTTP.
- The certificate authority's private key is readable only by the proxy's own user.
- **There are no passwords.** Anyone who can reach the box on its network can use everything: read, ask, add and remove collections, start and pause downloads. Being on the network is the permission; on a hotspot, the Wi-Fi password is what grants it. Do not put the box on a network you do not trust.
- The web app runs as an unprivileged user and may run a short list of commands as root (`update`, `update maps`, `pause`, `resume`, `content add` and `remove`, `maps add`, `refresh` and `remove`, and `clock set`), each argument checked against a strict pattern. Every action must carry a header that a page on another website cannot send, and actions are limited to 30 a minute for everyone together. Because that limit is shared, one device on the network can use it up and make the buttons wait a minute for everyone; `sudo faredge update|pause|resume` on the box itself always works.
- **The box answers only to its own names.** A web page you visit could otherwise point its own domain name at the box ("DNS rebinding") and use it from your browser. Everything on the box is served only when it is addressed by an IP address, a one-word name (`faredge`), a name with an ending that cannot be bought on the internet (`.lan`, `.local`, `.home.arpa`, `.internal`), the machine's own hostname, or a name given to the installer (`ALIAS`, `TLS_NAMES`, `TLS_DEFAULT`). If you reach the box by another name, add it to `TLS_NAMES`. The proxy checks this for all of it, the library and the maps included, and the web app, Ask and Files check again themselves. A Tailscale name (`ts.net`) belongs in `TLS_NAMES` too: without it only the library and the maps open, not the home page, Manage, Ask or Files.
- Anything running as the library's user (`kiwix`) can also run those commands, so a fault in the library server that let an attacker run code would let them add or remove collections and maps, and set the clock while the box has not confirmed the time. It could not do more than that as root.
- A generated Wi-Fi password has 12 random characters.

## Safety

Over plain HTTP, anyone on the same network can see which pages are read.

The script runs as root and reconfigures networking. Run it only on a Pi
dedicated to this job. It comes with no warranty (see `LICENSE`).

## License

MIT. The content collections the script downloads are separate works with
their own licences, published by their respective projects.

## Versions and releases

`VERSION` holds the version (semantic versioning). `faredge version`, `faredge status` and the web app all report the version that is installed. Changes are listed in [CHANGELOG.md](CHANGELOG.md).

**Upgrading a box:** download the new release and run its installer, the same command as a first install. Settings and the Wi-Fi password are kept. (`faredge install` re-runs the copy already on the box, so it does not upgrade.)

**Which file to download:** on the releases page, take `far-edge-os-<version>.tar.gz` and `SHA256SUMS` from the attached files. GitHub also offers a "Source code" archive of its own; that one has different bytes and will not match the checksum.

To cut a release:

1. Set the new number in `VERSION`, add a `## <version> (<date>)` section to `CHANGELOG.md`, merge.
2. Tag that commit: `git tag -a v$(cat VERSION) -m "Far Edge OS $(cat VERSION)" && git push origin v$(cat VERSION)`.
3. `scripts/release.sh` builds `dist/far-edge-os-<version>.tar.gz` and `dist/SHA256SUMS`. Everything is read from the tag, not the working tree. It refuses to run if the tag is missing, its `VERSION` differs, or the changelog has no section for it.
4. `scripts/release.sh --publish` also creates the GitHub release with both files attached.

The archive is `git archive` of the tag with fixed settings, so rebuilding from the same tag gives the same files. The published checksum covers the compressed file; a different gzip program can compress the same files to different bytes, so compare contents (`tar xzf` both and `diff -r`) if a rebuilt checksum differs.

A box installed before 0.5.0 used other names for the command, the settings and the services. The new installer carries them over the first time it runs, with the hotspot's name and password, and removes the old command.

The container files (`Dockerfile`, `docker-compose.yml`, `docker-compose.sim.yml`, `sim/`) and the tests are in the repository, not in the release archive.

**Container images.** Publishing a release builds an image for Raspberry Pi (arm64) and PC (amd64), `ghcr.io/tekn0kratic/far-edge-os:<version>` (`.github/workflows/images.yml`). The `stable` tag is the highest release that has an image and is not marked as a prerelease. Changes to the software on main are published as `edge` (and `sha-<commit>`), for trying the newest work; they have not been tested on hardware. A deployment can run the image with no checkout of this repository; it is the same container the compose file here builds.

**Nothing private is in an image.** Only the files the box runs go in (`.dockerignore` is an allowlist). Before anything is pushed, `scripts/check-image.sh` checks the image built for each of the two and stops the publish if it finds, in the project's own files in the image, a secret (gitleaks, plus known token and key formats) or any email address other than GitHub no-reply and example addresses; a secret in the image's settings or build steps, or state a box makes for itself (settings, passwords, the certificate authority, SSH keys, models). Run it on any image: `scripts/check-image.sh <image>`. `scripts/check.sh` applies the same email and token rules to the repository.
