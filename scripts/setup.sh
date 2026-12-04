#!/usr/bin/env bash
# Prepare a Debian or Ubuntu VPS for an agent sandbox, once, as root: packages, Docker, a user, the firewall.
set -euo pipefail

# The same id as the containers' agent user, so the sandbox's files belong to it.
readonly USER_NAME=riskapp GROUP_NAME=riskapp USER_ID=10001 GROUP_ID=10001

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
Usage: $0 [root@VPS] [--no-firewall]

Run once as root on a Debian or Ubuntu VPS, or from your computer with root@VPS.
Then deploy as riskapp (UID/GID 10001): scripts/deploy.sh.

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

check_account() {
    local account group
    if account="$(getent passwd "$USER_NAME")"; then
        [[ "$(id -u "$USER_NAME")" == "$USER_ID" && "$(id -g "$USER_NAME")" == "$GROUP_ID" ]] \
            || { fail "$USER_NAME exists with another UID or GID; expected $USER_ID:$GROUP_ID"; exit 1; }
    fi
    if account="$(getent passwd "$USER_ID")" && [[ "${account%%:*}" != "$USER_NAME" ]]; then
        fail "UID $USER_ID belongs to ${account%%:*}, not $USER_NAME"; exit 1
    fi
    if group="$(getent group "$GROUP_NAME")" && [[ "$(cut -d: -f3 <<<"$group")" != "$GROUP_ID" ]]; then
        fail "$GROUP_NAME exists with another GID; expected $GROUP_ID"; exit 1
    fi
    if group="$(getent group "$GROUP_ID")" && [[ "${group%%:*}" != "$GROUP_NAME" ]]; then
        fail "GID $GROUP_ID belongs to ${group%%:*}, not $GROUP_NAME"; exit 1
    fi
}

user_account() {
    sec "User $USER_NAME"
    if getent group "$GROUP_NAME" >/dev/null; then
        ok "group exists"
    else
        groupadd --gid "$GROUP_ID" "$GROUP_NAME"
        ok "group created"
    fi
    if id "$USER_NAME" >/dev/null 2>&1; then
        ok "exists"
    else
        useradd --uid "$USER_ID" --gid "$GROUP_NAME" --create-home --home-dir /home/riskapp --shell /bin/bash "$USER_NAME"
        ok "created"
    fi
    # in the docker group before the first login: no newgrp
    if [[ " $(id -nG "$USER_NAME") " != *" docker "* ]]; then
        usermod -aG docker "$USER_NAME"
    fi
    ok "in the docker group"
    local home
    home="$(getent passwd "$USER_NAME" | cut -d: -f6)"
    if [[ -s /root/.ssh/authorized_keys ]]; then
        if [[ ! -d "$home/.ssh" || "$(stat -c '%a:%u:%g' "$home/.ssh")" != "700:$USER_ID:$GROUP_ID" ]]; then
            install -d -m 700 -o "$USER_NAME" -g "$GROUP_NAME" "$home/.ssh"
        fi
        if ! cmp -s /root/.ssh/authorized_keys "$home/.ssh/authorized_keys" ||
            [[ "$(stat -c '%a:%u:%g' "$home/.ssh/authorized_keys")" != "600:$USER_ID:$GROUP_ID" ]]; then
            install -m 600 -o "$USER_NAME" -g "$GROUP_NAME" /root/.ssh/authorized_keys "$home/.ssh/authorized_keys"
        fi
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

remote() {
    local target="$1"; shift
    [[ "${target%%@*}" == root ]] || { fail "setup.sh requires root@VPS, not $target"; exit 1; }
    scp -q "$0" "$target:setup.sh"
    # shellcheck disable=SC2029
    exec ssh -t "$target" "bash setup.sh $(printf '%q ' "$@")"
}

main() {
    if [[ "${1:-}" == *@* ]]; then remote "$@"; fi
    FIREWALL=1
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --no-firewall) FIREWALL=0 ;;
            -h | --help) usage 0 ;;
            *) fail "unknown option: $1"; usage ;;
        esac
        shift
    done
    sec "System"
    check_system
    check_account
    packages
    user_account
    firewall
    printf "\n%sReady.%s Deploy as riskapp from your computer:\n" "$B$GRN" "$R"
    printf "  bash deploy.sh riskapp@VPS\n"
    printf "Fill ~/sandbox/.env on the VPS and run deploy.sh again.\n"
    printf "Or on the VPS:\n  su - riskapp\n  bash deploy.sh\n  # fill ~/sandbox/.env\n  bash deploy.sh\n"
}

main "$@"
