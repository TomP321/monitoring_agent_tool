# syntax=docker/dockerfile:1.7
#
# The agents' machine as an image: a GNOME desktop that needs neither a screen nor a graphics card, pcctl to see
# and drive it, Claude Code and Codex to work in it, the 3D tools, and an MCP gateway to reach it from outside.
#
# Everything in here is named in this file: nothing is copied from the machine that builds it except the pcctl
# sources (see .dockerignore). No account, key or personal file can end up in the image because none is in the
# build context; `sandboxctl audit` checks the result anyway.
#
# Build it with `sandbox/sandboxctl build` (which passes the versions found on this machine), or by hand from
# the repository root:  docker build -f sandbox/Dockerfile -t agent-sandbox .

ARG UBUNTU_VERSION=26.04
FROM ubuntu:${UBUNTU_VERSION} AS base

ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 LC_ALL=C.UTF-8

# --- the desktop: GNOME Shell (headless backend), PipeWire for screen capture, Mesa to draw without a GPU ------
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked --mount=type=cache,target=/var/lib/apt,sharing=locked \
    rm -f /etc/apt/apt.conf.d/docker-clean && apt-get update && apt-get install -y --no-install-recommends \
        gnome-shell gnome-settings-daemon gsettings-desktop-schemas dconf-gsettings-backend dconf-cli \
        dbus dbus-daemon dbus-user-session xwayland \
        pipewire pipewire-bin wireplumber libspa-0.2-modules \
        gstreamer1.0-pipewire gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad \
        gstreamer1.0-tools gstreamer1.0-libav \
        python3 python3-gi python3-gi-cairo gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gir1.2-gtk-4.0 \
        gir1.2-gtk-3.0 gir1.2-adw-1 gir1.2-gdkpixbuf-2.0 gir1.2-atspi-2.0 at-spi2-core \
        libgl1-mesa-dri libegl-mesa0 libglx-mesa0 libgbm1 libegl1 libgl1 libgles2 libopengl0 \
        mesa-vulkan-drivers libvulkan1 mesa-utils vulkan-tools \
        adwaita-icon-theme fonts-ubuntu fonts-dejavu-core fonts-liberation fonts-noto-core fonts-noto-color-emoji \
        xdg-utils xdg-user-dirs shared-mime-info desktop-file-utils libglib2.0-bin \
        ptyxis nautilus gnome-text-editor loupe

# --- what an agent expects from a workstation -----------------------------------------------------------------
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl wget git openssh-client gnupg sudo tini \
        less nano vim-tiny file tree jq ripgrep fd-find unzip zip xz-utils zstd bzip2 rsync \
        procps psmisc htop iproute2 iputils-ping dnsutils net-tools lsof strace \
        build-essential pkg-config cmake python3-pip python3-venv python3-dev python3-numpy \
        nodejs npm ffmpeg imagemagick

# --- 3D: modelling, CAD, checking and converting meshes -------------------------------------------------------
# Blender and FreeCAD come from their publishers (the versions the workstation runs, see the build arguments);
# libraries they load at run time and do not bundle are installed here.
ARG WITH_3D=1
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked --mount=type=cache,target=/var/lib/apt,sharing=locked \
    if [ "$WITH_3D" = "1" ]; then apt-get update && apt-get install -y --no-install-recommends \
        openscad f3d admesh \
        libxi6 libxxf86vm1 libxfixes3 libxrender1 libxkbcommon0 libxkbcommon-x11-0 libsm6 libice6 libxext6 libx11-6 \
        libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 \
        libxcb-shape0 libxcb-xinerama0 libxcb-xkb1 libdecor-0-0 libwayland-client0 libwayland-cursor0 \
        libwayland-egl1 libfontconfig1 libfreetype6 libnss3 libasound2t64 libpulse0 libfuse2t64 libglu1-mesa; fi

ARG BLENDER_VERSION=5.3.0
ARG BLENDER_SHA256=dacb8264197a3f7fda6001285a5a506fc97ee943881261c2c3bd63c882f22e05
RUN if [ "$WITH_3D" = "1" ] && [ -n "$BLENDER_VERSION" ]; then set -eux; \
        series="${BLENDER_VERSION%.*}"; f="blender-${BLENDER_VERSION}-linux-x64.tar.xz"; \
        curl -fsSL -o "/tmp/$f" "https://download.blender.org/release/Blender${series}/$f"; \
        if [ -n "$BLENDER_SHA256" ]; then echo "$BLENDER_SHA256  /tmp/$f" | sha256sum -c -; fi; \
        mkdir -p /opt/blender && tar -xJf "/tmp/$f" -C /opt/blender --strip-components=1 && rm "/tmp/$f"; \
        ln -s /opt/blender/blender /usr/local/bin/blender; \
        sed -e 's|^Exec=blender|Exec=/opt/blender/blender|' -e 's|^Icon=blender|Icon=/opt/blender/blender.svg|' \
            /opt/blender/blender.desktop > /usr/share/applications/blender.desktop; \
    fi

ARG FREECAD_VERSION=1.1.4
RUN if [ "$WITH_3D" = "1" ] && [ -n "$FREECAD_VERSION" ]; then set -eux; \
        f="FreeCAD_${FREECAD_VERSION}-Linux-x86_64-py311.AppImage"; \
        base="https://github.com/FreeCAD/FreeCAD/releases/download/${FREECAD_VERSION}"; \
        cd /tmp && curl -fsSL -O "$base/$f" && curl -fsSL -O "$base/$f-SHA256.txt"; \
        sha256sum -c "$f-SHA256.txt"; \
        chmod +x "$f" && "./$f" --appimage-extract >/dev/null && mv squashfs-root /opt/freecad && rm -f "$f" "$f-SHA256.txt"; \
        chmod -R a+rX /opt/freecad; \
        printf '#!/bin/sh\nexec /opt/freecad/AppRun "$@"\n' > /usr/local/bin/freecad; \
        printf '#!/bin/sh\nexec /opt/freecad/usr/bin/freecadcmd "$@"\n' > /usr/local/bin/freecadcmd; \
        chmod +x /usr/local/bin/freecad /usr/local/bin/freecadcmd; \
        printf '[Desktop Entry]\nType=Application\nName=FreeCAD\nExec=/usr/local/bin/freecad %%F\nIcon=/opt/freecad/org.freecad.FreeCAD.svg\nCategories=Graphics;Engineering;\n' \
            > /usr/share/applications/org.freecad.FreeCAD.desktop; \
    fi

# --- a browser (Mozilla's own package: Ubuntu's firefox is a snap, and snaps do not run in a container) --------
ARG WITH_FIREFOX=1
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked --mount=type=cache,target=/var/lib/apt,sharing=locked \
    if [ "$WITH_FIREFOX" = "1" ]; then set -eux; \
        install -d -m 0755 /etc/apt/keyrings; \
        curl -fsSL https://packages.mozilla.org/apt/repo-signing-key.gpg -o /etc/apt/keyrings/packages.mozilla.org.asc; \
        echo "deb [signed-by=/etc/apt/keyrings/packages.mozilla.org.asc] https://packages.mozilla.org/apt mozilla main" \
            > /etc/apt/sources.list.d/mozilla.list; \
        printf 'Package: *\nPin: origin packages.mozilla.org\nPin-Priority: 1000\n' > /etc/apt/preferences.d/mozilla; \
        apt-get update && apt-get install -y --no-install-recommends firefox; \
    fi

# --- the agents: fixed versions, installed for every user, never updating themselves ---------------------------
ARG CLAUDE_CODE_VERSION=stable
RUN set -eux; export HOME=/tmp/claude-install; mkdir -p "$HOME"; \
    curl -fsSL https://claude.ai/install.sh | bash -s -- "$CLAUDE_CODE_VERSION"; \
    install -D -m 0755 "$(readlink -f "$HOME/.local/bin/claude")" /opt/claude/claude; \
    ln -s /opt/claude/claude /usr/local/bin/claude; rm -rf "$HOME"; \
    HOME=/tmp/claude-home /usr/local/bin/claude --version; rm -rf /tmp/claude-home

ARG CODEX_VERSION=0.172.0
RUN set -eux; cd /tmp; f="codex-x86_64-unknown-linux-musl.tar.gz"; \
    curl -fsSL -O "https://github.com/openai/codex/releases/download/rust-v${CODEX_VERSION}/$f"; \
    tar -xzf "$f"; install -D -m 0755 codex-x86_64-unknown-linux-musl /opt/codex/codex; rm -f "$f" codex-x86_64-unknown-linux-musl; \
    HOME=/tmp/codex-home /opt/codex/codex --version; rm -rf /tmp/codex-home

# --- the user the agents work as ------------------------------------------------------------------------------
ARG AGENT_UID=1000
ARG AGENT_SUDO=1
RUN set -eux; \
    if getent passwd "$AGENT_UID" >/dev/null; then userdel -r "$(getent passwd "$AGENT_UID" | cut -d: -f1)" 2>/dev/null || true; fi; \
    groupadd -g "$AGENT_UID" agent; useradd -m -u "$AGENT_UID" -g agent -G video,audio,render -s /bin/bash agent; \
    if [ "$AGENT_SUDO" = "1" ]; then echo 'agent ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/agent; chmod 0440 /etc/sudoers.d/agent; fi; \
    install -d -m 0700 -o agent -g agent "/run/user/$AGENT_UID"; \
    install -d -m 0755 -o agent -g agent /run/dbus; \
    rm -rf /run/systemd; \
    install -d -m 1777 /tmp/.X11-unix /tmp/.ICE-unix; \
    dbus-uuidgen --ensure=/etc/machine-id

# --- pcctl and the sandbox's own programs ---------------------------------------------------------------------
COPY bin /opt/pcctl/bin
COPY pcctl /opt/pcctl/pcctl
COPY extension /opt/pcctl/extension
COPY data /opt/pcctl/data
COPY sandbox/image/bin/ /usr/local/bin/
COPY sandbox/image/etc/ /etc/
COPY sandbox/image/share/ /usr/local/share/sandbox/
RUN set -eux; ln -s /opt/pcctl/bin/pcctl /usr/local/bin/pcctl; \
    mkdir -p /usr/share/gnome-shell/extensions; \
    ln -s /opt/pcctl/extension/pcctl@local /usr/share/gnome-shell/extensions/pcctl@local; \
    python3 -m compileall -q /opt/pcctl/pcctl; \
    chmod 0755 /usr/local/bin/sandbox-session /usr/local/bin/sandbox-accounts /usr/local/bin/sandbox-run /usr/local/bin/codex; \
    HOME=/tmp/pcctl-home pcctl --version; rm -rf /tmp/pcctl-home /root/.cache /root/.local /root/.config

ARG IMAGE_VERSION=dev
ARG IMAGE_REVISION=unknown
LABEL org.opencontainers.image.title="agent-sandbox" \
      org.opencontainers.image.description="Headless GNOME desktop for AI agents: pcctl (screen, input, journal, video), Claude Code, Codex, 3D tools, MCP gateway" \
      org.opencontainers.image.version="${IMAGE_VERSION}" \
      org.opencontainers.image.revision="${IMAGE_REVISION}"

ENV XDG_RUNTIME_DIR=/run/user/${AGENT_UID} \
    DISABLE_AUTOUPDATER=1 \
    SANDBOX_IMAGE_VERSION=${IMAGE_VERSION} \
    NVIDIA_DRIVER_CAPABILITIES=all

USER agent
WORKDIR /home/agent
EXPOSE 8765
VOLUME /home/agent
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8765/healthz >/dev/null || exit 1
ENTRYPOINT ["tini", "--", "/usr/local/bin/sandbox-session"]
