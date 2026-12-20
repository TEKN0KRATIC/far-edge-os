# Far Edge OS simulator (Docker)

Runs the real `install.sh` in a container that stands in for a
Raspberry Pi, so you can watch the whole setup happen and browse the result
without any hardware. It is the variant the failure tests use; to run the product itself, use the
compose file at the top of the repository (`docker compose up --build`).

```bash
export COMPOSE_FILE=docker-compose.sim.yml    # so the commands below mean this variant
docker compose up --build
```

Then open **http://localhost:8480** (or **https://localhost:8444**) for the library and **https://localhost:8444/admin/**
for the console (admin password `simulated-admin`). The old console address, http://localhost:8481, redirects there. Stop with Ctrl-C; remove everything with:

```bash
docker compose down -v
```

## What is real and what is simulated

| Part | In the simulator |
|---|---|
| The script and `admin/` | **Real and unmodified**, mounted read-only from the repo root |
| Raspberry Pi OS | Debian trixie (arm64 on Apple Silicon, same architecture as a Pi) |
| `apt-get`, `kiwix-tools`, `kiwix-manage`, `kiwix-serve` | **Real** |
| Downloads from download.kiwix.org | **Real**, but a short list of tiny titles (about 50 MB in total) replaces the 100 GB+ default list. Only the copy inside the container is edited. |
| The SSD mounted at `/srv/zim` | A Docker volume (it is a real mount point, so the script's check passes) |
| `systemctl` | A shim that starts each service (Kiwix, the console and the proxy) using the `User=`, `Environment=` and `ExecStart=` from the unit file the script wrote |
| The update page, `sudo` and its `sudoers` rule | **Real** |
| `nmcli` (NetworkManager) | A shim that records every call and remembers the hotspot profile, so re-runs exercise the delete-and-recreate path |
| `rfkill` | A shim that records the call |
| The hotspot at `10.42.0.1` | A Docker network on `10.42.0.0/24` with the box at `10.42.0.1` |
| `box.lan` name lookup | A Docker network alias |
| A phone on the hotspot | The `client` container, which fetches the library by name and by IP and lists the catalogue |

After the script finishes, the box prints a report: the systemd unit, the DNS
alias file, every NetworkManager command the script issued, and the library contents.

## Options

Set these as environment variables in front of the `docker compose` command.

| Variable | Default | Effect |
|---|---|---|
| `SSID`, `WIFI_PASS`, `ALIAS`, `WIFI_COUNTRY`, `SKIP_DOWNLOAD` | as in the script | Passed straight through to the script |
| `SIM_HOST_PORT` | `8480` | Library port on your computer |
| `SIM_HTTPS_PORT` | `8444` | HTTPS port on your computer |
| `SIM_ADMIN_PORT` | `8481` | Old console port on your computer (redirects) |
| `ADMIN_PASS` | `simulated-admin` | Admin password for the update page |
| `SIM_ZIMS` | three tiny titles | Space-separated `folder/prefix` entries to download |
| `SIM_FULL_CONTENT` | unset | Set to `1` to use the script's own full list (over 100 GB) |

## Things to try

```bash
# Update on command, watch it, pause it, resume it.
# First add a mid-sized title (266 MB) so there is something worth pausing:
docker compose exec box \
  sed -i 's#^ZIMS=(#ZIMS=(\n  "wikivoyage/wikivoyage_en_all_nopic"#' /usr/local/lib/faredge/install.sh
docker compose exec box faredge update
docker compose exec box faredge status
docker compose exec box faredge pause
docker compose exec box faredge status   # State: paused, partial file kept
docker compose exec box faredge resume
docker compose exec box faredge log

# Re-run the installer inside the running box (hotspot re-creation)
docker compose exec box /opt/far-edge-os/install.sh

# Validation: a password that is too short must be rejected
docker compose exec -e WIFI_PASS=short box /opt/far-edge-os/install.sh

# See what the script asked NetworkManager to do
docker compose exec box cat /var/log/sim/nmcli.log
```

## What it cannot tell you

- Whether the Wi-Fi hotspot works on your Pi's radio, its range, or how many clients it carries.
- Anything about power, heat, NVMe boards or SD cards.
- Real systemd behaviour (boot ordering, `RequiresMountsFor`, restart on crash).
- Whether real phones resolve `box.lan` (private DNS and VPN settings can interfere).

Always finish with the offline test on real hardware described in the build guide.
