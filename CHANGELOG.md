# Changelog

All notable changes to Far Edge OS. Versions follow [semantic versioning](https://semver.org/).

## 0.3.0 (2026-12-18)

- **Ask the library** (optional, `ASK=1`): a page at `/ask/` where a small local language model answers questions from the stored collections, shows the passages it used with links to the articles, and takes follow-up questions. Needs an Ollama-compatible model server (`ASK_SERVER`); in a container, `--profile ask` starts one. See `ask/README.md` for how it works and how little has been measured so far.
- The console links to the Ask page when it is on; `prepperbox status` and `prepperbox doctor` report it.
- The release archive now needs its `ask/` folder next to the installer, like `admin/`.

Not yet tested on real Raspberry Pi hardware.

## 0.2.0 (2026-12-18)

A server for any network, not only a Wi-Fi hotspot.

- **Hotspot optional** (`HOTSPOT=1|0|auto`). With it off, the box serves the network it is plugged into. Auto makes a hotspot only where a Wi-Fi adapter exists.
- **Content modes** (`CONTENT=full|sample|proxy`, or your own `CONTENT_LIST`). `sample` fetches three small collections. `proxy` stores nothing and passes requests to an upstream library.
- **HTTPS.** A reverse proxy (Caddy) is now the only thing that listens on the network. By default the box creates its own certificate authority on first start; the root certificate is offered at `/ca.crt` with instructions at `/trust`, and `prepperbox ca` prints its fingerprint. `TLS=custom` takes your certificate; `TLS=off` keeps plain HTTP only.
- **The console** (formerly "update page") is at `/admin/`, served over HTTPS when TLS is on. It shows how the box is set up. The old address on port 8080 redirects.
- **Run it in a container** with `docker-compose.server.yml`.
- The library server and the console now listen only on the machine itself.

Upgrading from 0.1.0: run the new installer. Reading over `http://` keeps working; bookmarks to `http://<box>:8080` are redirected to `https://<box>/admin/`, where browsers warn until the box's certificate is trusted on that device.

Not yet tested on real Raspberry Pi hardware.

## 0.1.0 (2026-12-17)

First versioned release.

- Installer for Raspberry Pi OS, Debian and Ubuntu: Kiwix library server on port 80, a Wi-Fi hotspot, and a `prepperbox` command.
- Content updates on command, from the command line or a web page on port 8080, with pause and resume. Downloads continue after an interruption and are checked against the SHA-256 checksums Kiwix publishes.
- Health check (`prepperbox doctor`), hotspot details (`prepperbox wifi`), version (`prepperbox version`).
- Hardened by default: root-owned library that the web server can only read, slow salted hash for the admin password, a limit on password attempts, generated Wi-Fi and admin passwords with no published defaults.
- Docker simulator that runs the real installer without hardware, with a failure test suite.

Not yet tested on real Raspberry Pi hardware.
