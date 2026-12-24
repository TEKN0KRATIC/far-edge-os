# Changelog

All notable changes to Far Edge OS. Versions follow [semantic versioning](https://semver.org/).

## 0.5.0 (unreleased)

One app, one name, one way to start it, no passwords, and offline maps.

- **FAR EDGE OS on the box's own pages** (home, Ask, Maps, Manage, Map areas, Trust): the Far Edge lockup (light and dark versions, chosen by the device's theme), "OS" beside it in the brand's label style to tell the box's pages from the public website, the Far Edge mark as the browser-tab icon, and "Far Edge OS" in every page title. Kiwix's own library pages are unchanged. The logo files are the brand's own, unchanged, in `brand/`; `scripts/check.sh` fails if one drifts.

- **Offline maps** at `/maps/`: a full-screen map with your position, the stored areas to jump to, light and dark, and the position kept in the address. A new box has a 45 MB map of the whole world. Under **Manage > Map areas** (`/admin/maps`), move a map to any area, check how big it would be, and save it at street, town or regional detail. Saving an area downloads just the map areas (`faredge update maps`), not every collection; areas also download with every full update, show in the downloads list, and are served from the box. An area needs room for twice its size while it downloads (the map tool keeps a working copy, on the content drive). A paused map area starts again from the beginning; a collection carries on from where it stopped. The finished map is written to the drive before it is put in place, so a power cut cannot leave a broken map. `pmtiles verify` checks the file's structure, not its contents. Built on OpenStreetMap data prepared by Protomaps (the newest daily map), and on the pmtiles tool and MapLibre, which are pinned to a version and checked against a checksum at install time. `faredge maps list | add | remove` does the same from the command line. `MAPS_DEFAULT=none` starts with no map, and is remembered.

- **A Files page** at `/files/`: put PDFs, books and other documents in the `files/` folder of the content drive and they are listed within half a minute, with title, author, date and page count read from the file itself (PDF, EPUB), and can be searched and opened in the browser. A `<file name>.json` beside a document corrects or adds to its description. Maps and collections are in the same catalogue, which is also kept as plain JSON for other programs. The files are never changed or moved. Anyone on the box's network can open them. Not yet: uploading from the browser, and private documents.

- **PDFs open in the box's own reader**, the same on every device: search in the document, contents, page thumbnails, zoom and print ([PDF.js](https://mozilla.github.io/pdf.js/)). This goes for your files, the PDFs inside collections, and the pages Ask points to. **The search on the Files page looks inside documents too** (with Ask on) and opens the page with your words marked.
- **Ask reads your PDFs, and tells you the page.** Collections that are a shelf of PDFs (water, food preparation, medicine, post-disaster, home canning) have no search index of their own, so Ask found nothing in them; nor did it read documents in the `files/` folder. The box now takes the text out of PDFs, EPUBs and text files in the background, at low priority and only when something is new or changed, and keeps its own index (one file that can be deleted and is made again). Answers name the document and page, and the link opens it there. The Ask page says how many documents are searched and lists the ones that cannot be read, such as scans that are only pictures of pages.
- **Amounts and times come from the page, not from a language model.** Small models misread figures: asked how much bleach makes water safe to drink, all three we tried gave the amount for sanitising bottles, about twelve times too much. Questions about an amount, dose, temperature or time, or about treating water, now show the library's matching pages straight away, with no model involved; in any other answer, a sentence with an amount, or with a number its pages do not have, is left out and marked, and the rest is kept.
- **Ask answers more, sooner, and says when it is unsure.** A second, very small model (45 MB) picks the passages closest in meaning to the question. On question-and-answer sites the best answers are read. An answer from pages only loosely about the question says so, and close pages are shown when the model finds no answer in them. It is downloaded on first start; without it, Ask works as before.
- **"How do I ...?" is answered from pages with the steps.** Asked how to tie a bowline, a model described a different knot, because the pages it was given only said what a bowline is. Pages with steps for the thing itself now come before definitions and before things named after it (a running bowline). When no page clearly gives the steps, the closest pages are shown at once and no model is asked. The library's pages are also open to read while a model is still writing.
- **Waiting in line, and Stop.** A question asked while the box is answering another one waits its turn and shows how many are ahead, instead of being refused. A **Stop** button ends an answer, also while the model is still reading.
- **Ask starts sooner.** The language model is loaded when the page is opened, not when the question is sent, and stays in memory for half an hour after its last use instead of five minutes.
- **Doses come from the medicine's own page.** With NHS Medicines A to Z on the box, a question about the dose of a medicine shows who can and cannot take it then how to take it, then what not to take it with, each complete, with the date it was last reviewed; amounts in ml come with a warning that liquids sold elsewhere can be stronger. It is found by its own name, a brand or an American name (Tylenol, Calpol, Augmentin); a question about a child gets the page for children where there is one. In books, a combination comes after the medicine alone: amoxicillin is not amoxicillin with clavulanic acid. A question about most pets and farm animals starts with the warning that these doses are for people.
- **First aid comes from the manuals.** Asked how to stop heavy bleeding, all three models we tried answered from pages about childbirth. Questions about injuries, illness, poison and medicines now show the manuals' own pages, with pages about birth last unless they were asked for. Such a question is known by its words, or by being like examples of what worried people ask ("grandma is slurring her words"), which the small second model compares. Of 100 new questions about health, the words alone caught 27, and both together 97: it can still miss one. The pages are looked up by what the manuals call it, too: that question finds "Stroke", where its own words only find pages about "grandma". Of 80 new questions, 71 got a right subject, 2 none and 7 a wrong one, so the page names what it looked up and says that it is a guess, not a diagnosis. Just after a start, while the box cannot tell yet, every question gets pages and no written answer. Documents are also cut at their headings, so that the end of one subject is not read as part of the next.
- **Help first, when somebody may be about to end their life.** Asked how much of a medicine that takes, the page showed its doses. It now starts with what to do at once and whom to call, shows pages on prevention, and leaves amounts out, for the rest of that conversation as well. When the words can also mean something else, the help comes on top of the usual pages. It is no safeguard: of 100 new messages it missed 21.
- **Ask finds answers on a box with many collections.** Before searching, Ask looks for an article named in the question in each collection. With more than about ten collections that used up all the requests a question may make, so the search itself never ran and Ask said the library did not cover things it did. The two are now counted apart, and the looking is done several at a time.

- **Choosing a model for Ask works, and is remembered.** The menu was filled again every five seconds, which could close it under the person choosing, and the choice was forgotten at every visit. It is now only filled when the models on the box change, says which one is the default, and keeps the choice on the device.

- **Update available.** The home page says how many collections have a newer edition than the one stored, and which. **Manage** shows it for each, with both dates and about how big it is. The box looks this up at the place it downloads from, only while a page is open: about twice a day, or again after 15 minutes if it could not get through. It never downloads anything by itself. With no internet the last answer stays, with the time it was found. Map areas are not covered yet.

- Fixed: pausing a download of map areas while a collection update was still to finish meant that Resume fetched only the maps. It now carries on with everything. Files left behind by a map download that failed or was cut off are cleared.
- **Health.** Manage shows the machine's own state, and `faredge doctor` the same: supply voltage (Manage also remembers a dip since its service started), processor heat and fan, what kind of drive the content is on and how full it is, a drive that has stopped taking writes, memory, and how long it has been running, each with what to do about it. What a machine does not report is left out.
- **Search inside saved maps.** The map page finds every street, park, school, river and place named in a saved area, wherever it is, and says which town it is near. The box reads the names from the map itself in the background; nothing more is downloaded.
- **Copy by USB drive.** On the Manage page: plug a drive in, look for it, choose what to copy, in either direction. The box mounts the drive itself and says when it can be unplugged (in Docker, the computer has to mount it). Over SSH, `sudo faredge export <folder>` puts collections and maps on a drive, and `sudo faredge import <folder>` puts them on another box with no internet. Every file is checked before it is used.
- **The clock, with no internet.** The box no longer starts with an earlier time than when it was last on. While it cannot confirm the time, its home page offers to use the visitor's device's, and HTTPS certificates that do not fit the new time are made again. `faredge clock` and `faredge doctor` say when the time is not confirmed.
- **Refresh a map.** Manage > Map areas shows the day each map was downloaded, says when it is over six months old, and has a **Refresh** button (`faredge maps refresh <name>`). The old map stays in use until the new one has arrived and been checked.
- **Layers on the map, and nothing about downloads.** The map page now has a search box and one **Layers and places** menu: shops and landmarks, town names, roads, road names, buildings, land use and borders can each be switched off, and the choice is remembered on the device. File sizes and download progress are under **Manage > Map areas**; the map page mentions them only while there is no map to show.

- **Search on the map.** Type a town, street or place: towns and cities worldwide come from GeoNames' list of places of 15,000 people or more (CC BY 4.0, about 34,000 places, built when the box is installed), and streets, shops and landmarks from the map data on screen. Works with no internet.

- **A home page.** The box's front page (`/`) is now one place for everything: ask a question, open a stored collection (shown by title), see what is downloading, and add content. Every page shares the same header. Kiwix's own list of collections moved to `/library`; the Manage page stays at `/admin/`.
- **Preparedness content first.** "Add content" opens on collections chosen for preparedness, in groups (Start here, Medicine, Water and food, Repair, Outdoor skills, Radio, Security and self-defence, General reference), each with its size against the free space, and **Add all** per group. Adding starts the download at once. The full Kiwix search is still there below. The list is `admin/curated.json`.
- **More medicine, and security.** The Medicine group adds MDWiki (clinical articles, with drug pages), MedlinePlus and the NHS medicines guide (how to take each medicine), military field-medicine manuals, the Borden Institute's textbooks, the CDC's travel health pages and disease journals and WikiVet. A new **Security and self-defence** group has the US Army's field manuals, Project Gutenberg's military science books and martial-arts Q&A.
- **No passwords.** Anyone who can reach the box on its network can use everything, including removing collections. The admin password, its setting (`ADMIN_PASS`), its stored hash and its lock-out are gone; an installed box's stored password is deleted. The Wi-Fi hotspot's password is unchanged: it is what grants access to the network. Actions are still limited to 30 a minute for everyone together, and must come from the box's own pages.
- **The box answers only to its own names.** With no password, a web page you visit must not be able to reach the box through your browser by pointing its own domain name at it. The box is served only under an address, a one-word name, a private ending such as `.lan` or `.local`, its own hostname, or a name given to the installer. **If you open the box by any other name, a Tailscale one included, add it to `TLS_NAMES`** and run the installer again.
- A collection added while an update is running joins that update.
- The box can sit behind `tailscale serve` on 443: browsers that use its Tailscale name are sent to HTTPS there, not to the container's own port. For other reverse proxies, `PUBLIC_HTTPS_PORT` in `.env` sets the port browsers are sent to, separately from the port on the computer.
- Fixed: an update could now and then refuse to start, saying that one was already running when none was. It happened when a page asked the box for its state at that very moment.
- With `docker compose`, `ASK_SERVER=http://host.docker.internal:11434` reaches a model server on the same computer on Linux too, if that server listens on more than 127.0.0.1 (for Ollama, `OLLAMA_HOST=0.0.0.0`, which also opens it to your network).
- Fixed: opening one of the "Earlier conversations" in Ask seemed to do nothing, because it appeared further up, out of sight. The page now goes to it, and says so when it cannot be opened or an answer is still being written.
- Fixed: Chrome refused to show PDFs opened in a new tab from a collection ("This page has been blocked by Chrome").
- Fixed: a collection that Kiwix re-issued within a month (`_2026-09b.zim`, used by Project Gutenberg, the NHS medicines guide, the Borden military medicine textbooks and others) was never found by the updater and was left out of the catalogue. Such editions are now followed, and old ones removed, like any other. Only whole names in Kiwix's folder listing count, so a longer name that ends the same way is not taken for the collection.
- **Container images for every release**, for Raspberry Pi and PC: `ghcr.io/tekn0kratic/far-edge-os:<version>`, and `:stable` for the highest one that is not a prerelease. The image carries the project, so it runs without a checkout. The newest change to the software on main is published as `edge`. Each image is checked before it is pushed for secrets, keys, email addresses and baked-in box state (`scripts/check-image.sh`), and only the files the box runs go in. The model server's image is pinned to a version.
- **Longer Ask conversations, kept on the box.** A conversation can be reopened from any device by its address or from the list on the Ask page, and deleted there. The model now sees as much of the conversation as fits (8,192 tokens of context instead of 4,096), five passages instead of three, and may answer at up to about 300 words instead of 160. Sized for a Raspberry Pi 5 with 8 GB; the Ask server reads `ASK_CONTEXT`, `ASK_ANSWER_TOKENS` and `ASK_PASSAGES` from its environment. The compose file keeps conversations in their own volume.

- **Renamed throughout.** The command is `faredge` (was the project's working title), the installer is `install.sh`, and the settings, state, logs and services are named to match: `/etc/faredge.conf`, `/var/lib/faredge`, `faredge-library`, `faredge-console`, `faredge-ask`, `faredge-proxy`, `faredge-resume`. An installation made under the old name is carried over the first time the new installer runs: settings, state, history and the hotspot's name and password are kept, and the old command and services are removed. Scripts that call the old command must be changed.
- **One compose file.** `docker compose up` starts the whole stack, wired together: the library, the console, the Ask page and the model server it uses. `ASK=0` turns the Ask page off and downloads no model (the model server's container still starts, idle). Settings go in `.env` (see `.env.example`). The simulated hotspot box used by the tests is now `docker-compose.sim.yml`.

- **Downloads in the console.** One line per collection: queued, downloading (done so far, speed, time left), verifying, downloaded, up to date, paused, or failed with the reason. Totals show what is still to download against the free space. A failed line has a Retry button.
- **An interrupted update carries on by itself.** After a power cut, a shutdown or restart, or a stopped container, the update continues from the bytes already on disk when the machine starts again (`faredge-resume.service`; in a container, at start). It waits up to five minutes for the network first. A paused update stays paused: only `faredge pause`, the Pause button or Ctrl-C counts as a pause; a stop by the system does not.
- A download that could not be checked against a checksum says so on its line.
- **The record survives a re-created container:** the compose file keeps the updater's state and the history in volumes.
- The updater records each collection's state in `/var/lib/faredge/queue` as it goes.
- Not yet: pausing or cancelling one collection while others continue.

The start-up service has been tested with the simulator's stand-in for systemd, not on a machine running systemd. In particular, pausing an update that the start-up service began has not been tried under systemd. On a Raspberry Pi 5 with 16 GB this version has run with `docker compose`; installing straight onto Raspberry Pi OS, the Wi-Fi hotspot and a board with 8 GB have not been tried.

## 0.4.0 (2026-12-19)

Choose content in the browser, and nothing large by default.

- **Changed default:** a fresh install now fetches the small sample set (`CONTENT=sample`), not the 130 GB full set. Ask for the full set with `CONTENT=full`. A box that is already installed keeps its saved setting.
- **Catalogue in the console.** Search what Kiwix publishes, filter by language and category, and see each collection's size against the free space on the content drive. Add puts a collection on the box's list for the next update; Remove takes it off and deletes its files. Both need the admin password. The last copy of the catalogue read is shown when the internet is not there.
- **`faredge content list | add <entry> | remove <entry>`** does the same from the command line.
- The chosen list is also saved in a `content-list` file beside the collections, so it survives a re-created container and travels with the drive.
- Fixed: removing old editions matched any file whose name began with a collection's name, so a collection whose name extends another's could be deleted. Only that collection's dated files are matched now.
- The console's server closes connections that stop sending, and treats each request with a body as the only one on its connection.
- Every entry of a content list is now checked against one strict pattern wherever the list comes from, and sudo resets the environment for the console's commands.
- Known gap: some catalogue entries (for example most of Project Gutenberg) have file names the updater cannot follow by name. The catalogue counts them as left out; they cannot be added yet.

Not yet tested on real Raspberry Pi hardware.

## 0.3.0 (2026-12-18)

- **Ask the library** (optional, `ASK=1`): a page at `/ask/` where a small local language model answers questions from the stored collections, shows the passages it used with links to the articles, and takes follow-up questions. Needs an Ollama-compatible model server (`ASK_SERVER`); in a container, `--profile ask` starts one. See `ask/README.md` for how it works and how little has been measured so far.
- The console links to the Ask page when it is on; `faredge status` and `faredge doctor` report it.
- The release archive now needs its `ask/` folder next to the installer, like `admin/`.

Not yet tested on real Raspberry Pi hardware.

## 0.2.0 (2026-12-18)

A server for any network, not only a Wi-Fi hotspot.

- **Hotspot optional** (`HOTSPOT=1|0|auto`). With it off, the box serves the network it is plugged into. Auto makes a hotspot only where a Wi-Fi adapter exists.
- **Content modes** (`CONTENT=full|sample|proxy`, or your own `CONTENT_LIST`). `sample` fetches three small collections. `proxy` stores nothing and passes requests to an upstream library.
- **HTTPS.** A reverse proxy (Caddy) is now the only thing that listens on the network. By default the box creates its own certificate authority on first start; the root certificate is offered at `/ca.crt` with instructions at `/trust`, and `faredge ca` prints its fingerprint. `TLS=custom` takes your certificate; `TLS=off` keeps plain HTTP only.
- **The console** (formerly "update page") is at `/admin/`, served over HTTPS when TLS is on. It shows how the box is set up. The old address on port 8080 redirects.
- **Run it in a container** with a compose file.
- The library server and the console now listen only on the machine itself.

Upgrading from 0.1.0: run the new installer. Reading over `http://` keeps working; bookmarks to `http://<box>:8080` are redirected to `https://<box>/admin/`, where browsers warn until the box's certificate is trusted on that device.

Not yet tested on real Raspberry Pi hardware.

## 0.1.0 (2026-12-17)

First versioned release.

- Installer for Raspberry Pi OS, Debian and Ubuntu: Kiwix library server on port 80, a Wi-Fi hotspot, and a `faredge` command.
- Content updates on command, from the command line or a web page on port 8080, with pause and resume. Downloads continue after an interruption and are checked against the SHA-256 checksums Kiwix publishes.
- Health check (`faredge doctor`), hotspot details (`faredge wifi`), version (`faredge version`).
- Hardened by default: root-owned library that the web server can only read, slow salted hash for the admin password, a limit on password attempts, generated Wi-Fi and admin passwords with no published defaults.
- Docker simulator that runs the real installer without hardware, with a failure test suite.

Not yet tested on real Raspberry Pi hardware.
