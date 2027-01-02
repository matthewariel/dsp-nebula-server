# Dyson Sphere Program (DSP) + Nebula dedicated server under Wine, with a real Steam client.
# The game and Steam are never in the image: at the first start the user signs in to Steam on the setup page,
# Steam downloads the game, and the mods come from Thunderstore. See README.md.
# Build: scripts/build.sh (reads the version pair below and sets the labels).

# Arch Linux base image, pinned by digest. Its packages come from one dated snapshot of the Arch Linux Archive
# (ARCH_SNAPSHOT), so two builds of the same commit get the same Wine and the same libraries.
# Wine asks for the ntsync kernel module, which any kernel package provides; a container uses the host's kernel,
# so none is installed (--assume-installed; that saves about 200 MB of kernel, modules and initramfs).
FROM archlinux:base@sha256:7ce4d7b3fadf988721f261c0905557907eaa30f6edc3ada279b0515cdfe567bc

ARG ARCH_SNAPSHOT=2026/12/14
RUN echo "Server = https://archive.archlinux.org/repos/${ARCH_SNAPSHOT}/\$repo/os/\$arch" >/etc/pacman.d/mirrorlist \
 && pacman -Syuu --noconfirm --needed --assume-installed NTSYNC-MODULE \
      wine xorg-server-xvfb xorg-xdpyinfo xdotool x11vnc imagemagick \
      python cabextract unzip rsync procps-ng iproute2 \
      ttf-dejavu ttf-liberation gnutls \
 && pacman -Scc --noconfirm \
 && mkdir -p /usr/share/doc/dsp-nebula-server \
 && { echo "Arch Linux Archive snapshot: ${ARCH_SNAPSHOT}"; pacman -Q; } >/usr/share/doc/dsp-nebula-server/packages.txt

# noVNC: static files only, used for the one-time Steam sign-in. websockify carries the page's VNC connection.
# Both are checked against the sha256 of the tested files. noVNC comes from GitHub's archive of the release tag;
# should GitHub ever change how it packs those archives, the check fails and the build stops (then compare the
# unpacked files and update NOVNC_SHA256). websockify is installed alone (--no-deps): its other requirements are
# only for token plugins and redis, and numpy only speeds up the masking of the small browser-to-server traffic
# (it logs "no 'numpy' module" once). pip is removed from its environment afterwards; nothing else uses it.
ARG NOVNC_VERSION=1.5.0
ARG NOVNC_SHA256=6a73e41f98388a5348b7902f54b02d177cb73b7e5eb0a7a0dcf688cc2c79b42a
ARG WEBSOCKIFY_VERSION=0.13.0
ARG WEBSOCKIFY_SHA256=ac497a8dafc7f51d28ca989f01cdf5f8add663a497d425a56b159dcb8d6a314c
RUN curl -fsSL -o /tmp/novnc.tar.gz https://github.com/novnc/noVNC/archive/refs/tags/v${NOVNC_VERSION}.tar.gz \
 && echo "${NOVNC_SHA256}  /tmp/novnc.tar.gz" | sha256sum -c - \
 && tar -xzf /tmp/novnc.tar.gz -C /opt && rm /tmp/novnc.tar.gz && mv /opt/noVNC-${NOVNC_VERSION} /opt/novnc \
 && python -m venv /opt/websockify \
 && echo "websockify==${WEBSOCKIFY_VERSION} --hash=sha256:${WEBSOCKIFY_SHA256}" >/tmp/websockify.txt \
 && /opt/websockify/bin/pip install --no-cache-dir --no-deps --only-binary :all: --require-hashes -r /tmp/websockify.txt \
 && /opt/websockify/bin/pip uninstall -y --no-cache-dir pip \
 && rm /tmp/websockify.txt \
 && ln -s /opt/websockify/bin/websockify /usr/local/bin/websockify \
 && echo "noVNC ${NOVNC_VERSION}, websockify ${WEBSOCKIFY_VERSION}" >>/usr/share/doc/dsp-nebula-server/packages.txt

RUN useradd -m -u 1000 -s /bin/bash dsp \
 && mkdir -p /game /steam /data /mods && chown dsp:dsp /steam /data /mods

# Each Nebula release is made for exactly one game build. This is the pair the image was tested with. The server
# itself follows the newest Nebula and the game build it is made for (bin/update.sh); the pin stays as "tested
# with" information and for the built-in checksums of the tested mods (bin/dsp-mods).
# tests/test-lib.sh checks that README.md names the same pair and that bin/dsp-mods has the checksums.
ARG NEBULA_VERSION=0.9.27
ARG DSP_GAME_VERSION=0.10.35.29659
ENV DSP_NEBULA_PIN=${NEBULA_VERSION} DSP_GAME_PIN=${DSP_GAME_VERSION}

ENV WINEPREFIX=/steam/prefix \
    WINEARCH=win64 \
    WINEDEBUG=-all \
    DISPLAY=:99 \
    LANG=C.UTF-8

# The WebUI's files (bin/dsp-web serves them, with noVNC's client code from /opt/novnc and the status file that the
# server keeps up to date in /tmp).
COPY web/ /opt/dsp-login/

COPY bin/entrypoint.sh bin/lib.sh bin/firstrun.sh bin/update.sh bin/server.sh bin/steam-login.sh bin/dsp-mods bin/dsp-notice bin/dsp-backup bin/dsp-steam bin/dsp-stop bin/dsp-web /usr/local/bin/
RUN chmod 755 /usr/local/bin/entrypoint.sh /usr/local/bin/server.sh /usr/local/bin/steam-login.sh /usr/local/bin/dsp-mods \
      /usr/local/bin/dsp-notice \
      /usr/local/bin/dsp-backup \
      /usr/local/bin/dsp-steam \
      /usr/local/bin/dsp-stop \
      /usr/local/bin/dsp-web \
 && chmod 644 /usr/local/bin/lib.sh /usr/local/bin/firstrun.sh /usr/local/bin/update.sh
COPY LICENSE THIRD-PARTY-NOTICES.md /usr/share/doc/dsp-nebula-server/
# Starts as root only to take ownership of the mounted folders, then drops to the dsp user (see entrypoint.sh).
ENV PUID=1000 PGID=1000 HOME=/home/dsp
WORKDIR /data
EXPOSE 8469/tcp 6080/tcp
# Healthy: the server listens on its port, or the first-run setup is still busy (signing in, downloading).
# The long start period covers Steam's start and loading a large save.
HEALTHCHECK --interval=60s --timeout=10s --start-period=30m --retries=3 CMD ["/usr/local/bin/entrypoint.sh", "health"]
# Run with `docker run --init` so signals and zombie processes are handled.
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["server"]
# Last, so a new date or version does not rebuild the layers above. The base image's own labels (Arch Linux's
# authors, source and license) are replaced, so none of them describes this image.
ARG IMAGE_VERSION=dev
ARG IMAGE_COMMIT=unknown
ARG IMAGE_CREATED=unknown
ARG IMAGE_SOURCE=https://github.com/matthewariel/dsp-nebula-server
# The WebUI's About and Server tabs show it (and backup.json records it).
ENV DSP_IMAGE_VERSION=${IMAGE_VERSION}
LABEL org.opencontainers.image.title="Dyson Sphere Program Nebula server" \
      org.opencontainers.image.description="Dyson Sphere Program (DSP) dedicated server with the Nebula Multiplayer Mod, under Wine with a real Steam client. The game is not in the image." \
      org.opencontainers.image.source="${IMAGE_SOURCE}" \
      org.opencontainers.image.url="${IMAGE_SOURCE}" \
      org.opencontainers.image.documentation="${IMAGE_SOURCE}#readme" \
      org.opencontainers.image.licenses="GPL-3.0-or-later" \
      org.opencontainers.image.version="${IMAGE_VERSION}" \
      org.opencontainers.image.revision="${IMAGE_COMMIT}" \
      org.opencontainers.image.created="${IMAGE_CREATED}" \
      org.opencontainers.image.base.name="docker.io/library/archlinux:base" \
      org.opencontainers.image.base.digest="sha256:7ce4d7b3fadf988721f261c0905557907eaa30f6edc3ada279b0515cdfe567bc" \
      org.opencontainers.image.authors="" \
      org.opencontainers.image.vendor="" \
      io.github.matthewariel.dsp-nebula-server.nebula="${NEBULA_VERSION}" \
      io.github.matthewariel.dsp-nebula-server.game="${DSP_GAME_VERSION}"
