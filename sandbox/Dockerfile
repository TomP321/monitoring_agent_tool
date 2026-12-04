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

# Four images come out of this file: VARIANT=plain, and VARIANT=cuda with NVIDIA's CUDA toolkit on top, each
# with the desktop (DESKTOP=1) or without it (DESKTOP=0, "headless": no GNOME, no screen, no video; agents work
# in the shell and every task is recorded as a terminal session instead). All run with or without a graphics
# card; the CUDA ones are for hosts that have an NVIDIA card and work that compiles or links against CUDA.
# The plain ones are built for x86-64 and ARM64 (linux/arm64: Docker on Apple Silicon Macs, ARM servers); every
# download below picks the machine's architecture (`uname -m`, which an emulated build reports as its target).
ARG UBUNTU_VERSION=26.04
ARG VARIANT=plain
FROM ubuntu:${UBUNTU_VERSION} AS os

ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 LC_ALL=C.UTF-8

# --- the desktop: GNOME Shell (headless backend), PipeWire for screen capture, Mesa to draw without a GPU ------
# Without the desktop: the session bus and the GObject bindings pcctl's daemon runs on (journal, load), and
# Mesa's EGL, with which Blender renders Eevee without a display.
ARG DESKTOP=1
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked --mount=type=cache,target=/var/lib/apt,sharing=locked \
    rm -f /etc/apt/apt.conf.d/docker-clean && apt-get update && \
    if [ "$DESKTOP" != "1" ]; then apt-get install -y --no-install-recommends \
        dbus dbus-daemon dbus-user-session \
        python3 python3-gi gir1.2-glib-2.0 gir1.2-gstreamer-1.0 gir1.2-gdkpixbuf-2.0 libglib2.0-bin \
        libgl1-mesa-dri libegl-mesa0 libglx-mesa0 libgbm1 libegl1 libgl1 libgles2 libopengl0 \
        mesa-vulkan-drivers libvulkan1 \
        fonts-dejavu-core fonts-liberation fonts-noto-core shared-mime-info; \
    else apt-get install -y --no-install-recommends \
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
        ptyxis nautilus gnome-text-editor loupe; fi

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
# Blender publishes Linux builds for x86-64 only: on ARM64 (Apple Silicon Macs, ARM servers) Ubuntu's package.
# blender.org sometimes refuses a download (403 from shared build machines): its mirrors carry the same file,
# and the checksum below is the same whoever serves it.
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked --mount=type=cache,target=/var/lib/apt,sharing=locked \
    if [ "$WITH_3D" = "1" ] && [ -n "$BLENDER_VERSION" ] && [ "$(uname -m)" != x86_64 ]; then \
        apt-get update && apt-get install -y --no-install-recommends blender; blender --version | head -1; \
    elif [ "$WITH_3D" = "1" ] && [ -n "$BLENDER_VERSION" ]; then set -eux; \
        series="${BLENDER_VERSION%.*}"; f="blender-${BLENDER_VERSION}-linux-x64.tar.xz"; \
        for site in https://download.blender.org https://ftp.nluug.nl/pub/graphics/blender \
                    https://mirror.clarkson.edu/blender; do \
            if curl -fsSL --retry 3 --retry-delay 5 -o "/tmp/$f" "$site/release/Blender${series}/$f"; then break; fi; \
        done; test -s "/tmp/$f"; \
        if [ -n "$BLENDER_SHA256" ]; then echo "$BLENDER_SHA256  /tmp/$f" | sha256sum -c -; fi; \
        mkdir -p /opt/blender && tar -xJf "/tmp/$f" -C /opt/blender --strip-components=1 && rm "/tmp/$f"; \
        ln -s /opt/blender/blender /usr/local/bin/blender; \
        sed -e 's|^Exec=blender|Exec=/opt/blender/blender|' -e 's|^Icon=blender|Icon=/opt/blender/blender.svg|' \
            /opt/blender/blender.desktop > /usr/share/applications/blender.desktop; \
    fi

ARG FREECAD_VERSION=1.1.4
RUN if [ "$WITH_3D" = "1" ] && [ -n "$FREECAD_VERSION" ]; then set -eux; \
        f="FreeCAD_${FREECAD_VERSION}-Linux-$(uname -m)-py311.AppImage"; \
        base="https://github.com/FreeCAD/FreeCAD/releases/download/${FREECAD_VERSION}"; \
        cd /tmp && curl -fsSL -O "$base/$f" && curl -fsSL -O "$base/$f-SHA256.txt"; \
        sha256sum -c "$f-SHA256.txt"; \
        # An AppImage marks itself with "AI\2" in the ELF header's padding, which hides it from QEMU's binfmt
        # entry in an emulated build: blank the mark (the runtime does not need it to extract itself).
        if [ "$(uname -m)" != x86_64 ]; then printf '\0\0\0' | dd of="$f" bs=1 seek=8 count=3 conv=notrunc 2>/dev/null; fi; \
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

# --- office: agents open the documents and spreadsheets they make, so that the screen video shows them -------
ARG WITH_OFFICE=1
ARG DESKTOP
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked --mount=type=cache,target=/var/lib/apt,sharing=locked \
    if [ "$WITH_OFFICE" = "1" ]; then apt-get update && apt-get install -y --no-install-recommends \
        libreoffice-writer libreoffice-calc libreoffice-impress libreoffice-style-colibre poppler-utils \
        $([ "$DESKTOP" = "1" ] && echo libreoffice-gtk3); fi
COPY sandbox/image/share/libreoffice-sandbox.xcd /tmp/libreoffice-sandbox.xcd
RUN if [ -d /usr/lib/libreoffice/share/registry ]; then \
        install -m 0644 /tmp/libreoffice-sandbox.xcd /usr/lib/libreoffice/share/registry/sandbox.xcd; fi; \
    rm -f /tmp/libreoffice-sandbox.xcd

# --- the agents: fixed versions, installed for every user, never updating themselves ---------------------------
ARG CLAUDE_CODE_VERSION=stable
RUN set -eux; export HOME=/tmp/claude-install; mkdir -p "$HOME"; \
    curl -fsSL https://claude.ai/install.sh | bash -s -- "$CLAUDE_CODE_VERSION"; \
    install -D -m 0755 "$(readlink -f "$HOME/.local/bin/claude")" /opt/claude/claude; \
    ln -s /opt/claude/claude /usr/local/bin/claude; rm -rf "$HOME"; \
    HOME=/tmp/claude-home /usr/local/bin/claude --version; rm -rf /tmp/claude-home

ARG CODEX_VERSION=0.172.0
# The whole package, not the lone binary: Codex runs its tools through codex-code-mode-host and codex-exec-server,
# which it looks for next to itself (without them it answers but cannot run a single command).
RUN set -eux; cd /tmp; f="codex-package-$(uname -m)-unknown-linux-musl.tar.gz"; \
    curl -fsSL -O "https://github.com/openai/codex/releases/download/rust-v${CODEX_VERSION}/$f"; \
    mkdir -p /opt/codex; tar -xzf "$f" -C /opt/codex --no-same-owner; rm -f "$f"; \
    test -x /opt/codex/bin/codex-code-mode-host -a -x /opt/codex/bin/codex-exec-server; \
    ln -s bin/codex /opt/codex/codex; \
    HOME=/tmp/codex-home /opt/codex/codex --version; rm -rf /tmp/codex-home

# --- conda (Miniforge, conda-forge): environments are made when a job needs one, and live in the home volume ----
ARG MINIFORGE_VERSION=26.9.4-2
RUN set -eux; cd /tmp; f="Miniforge3-${MINIFORGE_VERSION}-Linux-$(uname -m).sh"; \
    base="https://github.com/conda-forge/miniforge/releases/download/${MINIFORGE_VERSION}"; \
    curl -fsSL -O "$base/$f"; curl -fsSL -O "$base/$f.sha256"; \
    echo "$(cut -d' ' -f1 "$f.sha256")  $f" | sha256sum -c -; \
    HOME=/tmp/conda-home bash "$f" -b -p /opt/conda; rm -rf "$f" "$f.sha256" /tmp/conda-home; \
    printf 'channels:\n  - conda-forge\nauto_activate_base: false\nalways_yes: true\nenvs_dirs:\n  - ~/.conda/envs\npkgs_dirs:\n  - ~/.conda/pkgs\n' > /opt/conda/.condarc; \
    ln -s /opt/conda/etc/profile.d/conda.sh /etc/profile.d/conda.sh; \
    /opt/conda/bin/conda clean -afy >/dev/null; rm -rf /root/.conda /root/.cache; \
    /opt/conda/bin/conda --version
ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/opt/conda/condabin \
    BASH_ENV=/etc/sandbox/bashenv.sh

# --- the user the agents work as ------------------------------------------------------------------------------
ARG AGENT_UID=10001
ARG AGENT_SUDO=1
RUN set -eux; \
    if getent passwd "$AGENT_UID" >/dev/null; then userdel -r "$(getent passwd "$AGENT_UID" | cut -d: -f1)" 2>/dev/null || true; fi; \
    groupadd -g "$AGENT_UID" agent; useradd -m -u "$AGENT_UID" -g agent -G "video,audio$(getent group render >/dev/null && echo ,render)" -s /bin/bash agent; \
    if [ "$AGENT_SUDO" = "1" ]; then echo 'agent ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/agent; chmod 0440 /etc/sudoers.d/agent; fi; \
    install -d -m 0700 -o agent -g agent "/run/user/$AGENT_UID"; \
    install -d -m 0755 -o agent -g agent /run/dbus /run/sandbox /var/lib/sandbox-monitor; \
    rm -rf /run/systemd; \
    install -d -m 1777 /tmp/.X11-unix /tmp/.ICE-unix; \
    dbus-uuidgen --ensure=/etc/machine-id

# --- the two variants -----------------------------------------------------------------------------------------
FROM os AS os-plain

FROM os AS os-cuda
# NVIDIA's own package repository. The driver is not here: it belongs to the host and is handed to the container
# by the NVIDIA Container Toolkit (docker run --gpus all). A driver runs CUDA of its own version or older, never
# newer, so the toolkit version follows the hosts' drivers; when NVIDIA's repository for this Ubuntu release
# does not carry that version, sandboxctl names the repository of an earlier release that does (CUDA_REPO): the
# packages install under /usr/local/cuda-X.Y and depend on little else.
ARG CUDA_PACKAGES="cuda-toolkit-13-2 libcudnn9-cuda-13 libcudnn9-dev-cuda-13"
ARG CUDA_REPO=""
ARG UBUNTU_VERSION
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked --mount=type=cache,target=/var/lib/apt,sharing=locked \
    set -eux; rel="${CUDA_REPO:-ubuntu$(echo "$UBUNTU_VERSION" | tr -d .)}"; cd /tmp; \
    arch=$(uname -m | sed 's/aarch64/sbsa/'); \
    curl -fsSL -O "https://developer.download.nvidia.com/compute/cuda/repos/$rel/$arch/cuda-keyring_1.1-1_all.deb"; \
    dpkg -i cuda-keyring_1.1-1_all.deb; rm cuda-keyring_1.1-1_all.deb; \
    for i in 1 2 3 4 5 6; do apt-get update -o APT::Update::Error-Mode=any && break; \
        echo "NVIDIA's index is being synced, again in 60 s" >&2; sleep 60; done; \
    apt-get install -y --no-install-recommends $CUDA_PACKAGES; \
    ls -d /usr/local/cuda
ENV PATH=/usr/local/cuda/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/opt/conda/condabin \
    CUDA_HOME=/usr/local/cuda \
    LD_LIBRARY_PATH=/usr/local/cuda/lib64
# No NVIDIA_VISIBLE_DEVICES here: by default a sandbox does not use the graphics card, even on a host whose
# Docker runs the NVIDIA runtime by default. The card is given only on request (sandboxctl init --gpu, i.e.
# compose.gpu.yaml, or `docker run --gpus all`).

FROM os-${VARIANT} AS final
ARG AGENT_UID=10001

# --- pcctl and the sandbox's own programs ---------------------------------------------------------------------
COPY bin /opt/pcctl/bin
COPY pcctl /opt/pcctl/pcctl
COPY extension /opt/pcctl/extension
COPY data /opt/pcctl/data
COPY sandbox/image/bin/ /usr/local/bin/
# Keep the actual source under /usr/local so sandboxctl audit still scans it.
COPY sandbox/image/lib/ /usr/local/lib/sandbox/
COPY sandbox/image/etc/ /etc/
COPY sandbox/image/share/ /usr/local/share/sandbox/
COPY sandbox/image/src/ /usr/local/src/sandbox/
RUN set -eux; ln -s /opt/pcctl/bin/pcctl /usr/local/bin/pcctl; \
    mkdir -p /opt/sandbox; ln -s /usr/local/lib/sandbox /opt/sandbox/lib; \
    mkdir -p /usr/share/gnome-shell/extensions; \
    ln -s /opt/pcctl/extension/pcctl@local /usr/share/gnome-shell/extensions/pcctl@local; \
    python3 -m compileall -q /opt/pcctl/pcctl /opt/sandbox/lib; \
    chmod 0755 /usr/local/bin/sandbox-* /usr/local/bin/codex; \
    gcc -O2 -fPIC -shared -Wall -o /usr/local/lib/sandbox-exectrace.so /usr/local/src/sandbox/exectrace.c; \
    HOME=/tmp/pcctl-home pcctl --version; rm -rf /tmp/pcctl-home /root/.cache /root/.local /root/.config

# From the next line on, every program started in the image reports itself (see sandbox-exectrace).
RUN echo /usr/local/lib/sandbox-exectrace.so > /etc/ld.so.preload

ARG VARIANT
ARG DESKTOP=1
ARG IMAGE_VERSION=dev
ARG IMAGE_REVISION=unknown
LABEL org.opencontainers.image.title="agent-sandbox" \
      org.opencontainers.image.description="Machine for AI agents: GNOME desktop without a screen (or, headless, no desktop at all), pcctl (screen, input, journal, video), Claude Code, Codex, 3D tools, MCP gateway" \
      org.opencontainers.image.version="${IMAGE_VERSION}" \
      org.opencontainers.image.revision="${IMAGE_REVISION}"

ENV XDG_RUNTIME_DIR=/run/user/${AGENT_UID} \
    DISABLE_AUTOUPDATER=1 \
    SANDBOX_IMAGE_VERSION=${IMAGE_VERSION} \
    SANDBOX_VARIANT=${VARIANT} \
    SANDBOX_DESKTOP=${DESKTOP} \
    NVIDIA_DRIVER_CAPABILITIES=all

USER agent
WORKDIR /home/agent
EXPOSE 8765
# No VOLUME here: it would give every container without its own mount on /home/agent (the monitor, the test runs
# of build and audit) an anonymous volume named by a hash. The home persists in the named volume the compose file
# mounts (`home`); with plain `docker run`, pass `-v NAME:/home/agent` to keep it.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8765/healthz >/dev/null || exit 1
ENTRYPOINT ["tini", "--", "/usr/local/bin/sandbox-session"]
