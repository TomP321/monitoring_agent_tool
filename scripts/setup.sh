#!/usr/bin/env bash
# Prepare a Debian or Ubuntu VPS for an agent sandbox, once, as root: packages, Docker, a user, the firewall.
set -euo pipefail

if [[ -t 1 ]]; then
    R=$'\033[0m'; B=$'\033[1m'; RED=$'\033[31m'; GRN=$'\033[32m'; YEL=$'\033[33m'; CYA=$'\033[36m'
else
    R=""; B=""; RED=""; GRN=""; YEL=""; CYA=""
fi
sec()  { printf "\n%s── %s ──%s\n" "$B$CYA" "$1" "$R"; }
ok()   { printf "  %s✓%s %s\n" "$GRN" "$R" "$1"; }
inf()  { printf "  %s·%s %s\n" "$CYA" "$R" "$1"; }
wrn()  { printf "  %s!%s %s\n" "$YEL" "$R" "$1"; }
fail() { printf "  %s✗%s %s\n" "$RED" "$R" "$1" >&2; }

usage() {
    cat >&2 <<EOF
Usage: $0 [--user NAME] [--no-firewall]

Run once as root on a fresh Debian or Ubuntu VPS. Then deploy as that user: scripts/deploy.sh.

  --user NAME     the user that runs the sandbox (default: sandbox); it gets root's SSH keys
  --no-firewall   leave the firewall alone (default: ufw lets in SSH, 80 and 443 only)
EOF
    exit "${1:-2}"
}

check_system() {
    [[ "$(id -u)" == 0 ]] || { fail "run it as root"; exit 1; }
    # shellcheck disable=SC1091
    . /etc/os-release
    [[ " ${ID:-} ${ID_LIKE:-} " == *" debian "* ]] || { fail "Debian or Ubuntu only, this is ${PRETTY_NAME:-unknown}"; exit 1; }
    ok "${PRETTY_NAME:-$ID}, $(uname -m)"
}

packages() {
    sec "Packages"
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -q >/dev/null
    apt-get install -y -q ca-certificates curl python3 ufw >/dev/null
    ok "ca-certificates curl python3 ufw"
    if ! command -v docker >/dev/null; then
        inf "installing Docker from get.docker.com (log: /var/log/sandbox-setup-docker.log)"
        curl -fsSL https://get.docker.com | sh >/var/log/sandbox-setup-docker.log 2>&1 \
            || { fail "Docker did not install: see /var/log/sandbox-setup-docker.log"; exit 1; }
    fi
    systemctl enable --now docker >/dev/null 2>&1 || true
    if docker info >/dev/null 2>&1; then
        ok "Docker $(docker version --format '{{.Server.Version}}')"
    else
        fail "Docker is installed but its daemon is not running: systemctl status docker"
        exit 1
    fi
}

user_account() {
    sec "User $USER_NAME"
    if id "$USER_NAME" >/dev/null 2>&1; then
        ok "exists"
    else
        useradd --create-home --shell /bin/bash "$USER_NAME"
        ok "created"
    fi
    # in the docker group before the first login: no newgrp
    usermod -aG docker "$USER_NAME"
    ok "in the docker group"
    local home
    home="$(getent passwd "$USER_NAME" | cut -d: -f6)"
    if [[ -s /root/.ssh/authorized_keys ]]; then
        install -d -m 700 -o "$USER_NAME" -g "$USER_NAME" "$home/.ssh"
        install -m 600 -o "$USER_NAME" -g "$USER_NAME" /root/.ssh/authorized_keys "$home/.ssh/authorized_keys"
        ok "root's SSH keys copied: ssh $USER_NAME@$(hostname -I | cut -d' ' -f1)"
    else
        wrn "root has no SSH keys to copy: log in as root and use su - $USER_NAME"
    fi
}

firewall() {
    sec "Firewall"
    if (( ! FIREWALL )); then
        wrn "left alone (--no-firewall)"
        return
    fi
    local ssh_port
    ssh_port="$(sshd -T 2>/dev/null | awk '$1 == "port" {print $2; exit}')"
    ufw allow "${ssh_port:-22}/tcp" >/dev/null
    ufw allow 80/tcp >/dev/null
    ufw allow 443/tcp >/dev/null
    ufw --force enable >/dev/null
    ok "ufw: ${ssh_port:-22}, 80 and 443 in, everything else closed"
    inf "the provider's firewall must let 80 and 443 in as well"
}

main() {
    USER_NAME=sandbox
    FIREWALL=1
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --user) USER_NAME="${2:?--user needs a name}"; shift ;;
            --no-firewall) FIREWALL=0 ;;
            -h | --help) usage 0 ;;
            *) fail "unknown option: $1"; usage ;;
        esac
        shift
    done
    sec "System"
    check_system
    packages
    user_account
    firewall
    printf "\n%sReady.%s Deploy as %s: bash deploy.sh --domain sandbox.example.org --email you@example.org\n" \
        "$B$GRN" "$R" "$USER_NAME"
}

main "$@"
