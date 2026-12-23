# Far Edge OS in a container: runs the real install.sh inside a Debian
# container that stands in for Raspberry Pi OS Lite (64-bit). systemd, nmcli,
# and rfkill are replaced by small shims (see sim/shims/) because a container
# has no init system and no Wi-Fi radio.
FROM debian:trixie-slim

ENV DEBIAN_FRONTEND=noninteractive
# Pre-install what the script installs so each run is fast. The script still
# runs its own apt-get step, which becomes a quick no-op.
RUN apt-get update -qq \
 && apt-get install -y -qq --no-install-recommends \
      kiwix-tools curl wget ca-certificates iproute2 procps util-linux python3 sudo caddy openssl poppler-utils \
 && rm -rf /var/lib/apt/lists/*

# The project itself, so a published image runs with nothing else beside it. The compose
# files in this repository mount the working copy over these for development.
COPY install.sh VERSION LICENSE /src/
COPY admin/ /src/admin/
COPY ask/ /src/ask/
COPY maps/ /src/maps/
COPY files/ /src/files/
COPY reader/ /src/reader/
COPY brand/ /src/brand/
# No secrets, settings or state are baked in: the box makes its passwords, certificate authority
# and settings when it first starts, into the volumes. scripts/check-image.sh checks this.

COPY sim/shims/ /opt/sim/shims/
COPY sim/entrypoint.sh /opt/sim/entrypoint.sh
RUN chmod +x /opt/sim/shims/* /opt/sim/entrypoint.sh
# Shims win over anything real that apt may install later (e.g. real nmcli).
ENV PATH=/opt/sim/shims:$PATH

EXPOSE 80 443 8080
HEALTHCHECK --interval=5s --timeout=3s --start-period=120s --retries=24 \
  CMD curl -fsS http://127.0.0.1/ >/dev/null && curl -fsS http://127.0.0.1:8082/api/status >/dev/null || exit 1
ENTRYPOINT ["/opt/sim/entrypoint.sh"]
