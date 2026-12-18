# Changelog

All notable changes to Far Edge OS. Versions follow [semantic versioning](https://semver.org/).

## 0.1.0 (2026-12-17)

First versioned release.

- Installer for Raspberry Pi OS, Debian and Ubuntu: Kiwix library server on port 80, a Wi-Fi hotspot, and a `prepperbox` command.
- Content updates on command, from the command line or a web page on port 8080, with pause and resume. Downloads continue after an interruption and are checked against the SHA-256 checksums Kiwix publishes.
- Health check (`prepperbox doctor`), hotspot details (`prepperbox wifi`), version (`prepperbox version`).
- Hardened by default: root-owned library that the web server can only read, slow salted hash for the admin password, a limit on password attempts, generated Wi-Fi and admin passwords with no published defaults.
- Docker simulator that runs the real installer without hardware, with a failure test suite.

Not yet tested on real Raspberry Pi hardware.
