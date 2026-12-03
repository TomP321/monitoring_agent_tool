#!/usr/bin/env bash
# Deploy an agent sandbox on a VPS without a graphics card (Ubuntu or Debian): installs Docker if it is missing,
# creates the sandbox and starts it.
#
#   on the VPS:           ./deploy.sh --domain sandbox.example.org --email you@example.org
#   from your computer:   ./deploy.sh root@VPS --domain sandbox.example.org --email you@example.org
#   without a domain:     ./deploy.sh [root@VPS]        (the VPS's IP address, with a certificate of its own CA)
#
#   --headless    the image without the desktop (less memory; no screen video)
#   --dir DIR     where the sandbox goes (default ~/sandbox)
#   anything else is passed to `sandboxctl init` (--claude api-key, --codex none, --name ..., see its --help)
#
# Ports 80 and 443 must reach the VPS (also in the provider's firewall). Keys for the agents, if you use API
# keys instead of subscriptions: export ANTHROPIC_API_KEY / OPENAI_API_KEY before running this.
set -euo pipefail
RELEASE=https://github.com/TomP321/monitoring_agent_tool/releases/latest/download
HERE="$(cd "$(dirname "$0")" && pwd)"

if [[ "${1:-}" == *@* ]]; then                     # from your computer: copy this script there and run it
    target="$1"; shift
    scp -q "$0" "$target:deploy.sh"
    # A checkout launcher depends on src/ and cannot be copied on its own.
    if [ -f "$HERE/sandboxctl" ] && python3 -c 'import sys, zipfile; sys.exit(not zipfile.is_zipfile(sys.argv[1]))' "$HERE/sandboxctl"; then
        scp -q "$HERE/sandboxctl" "$target:sandboxctl"
    fi
    exec ssh -t "$target" "ANTHROPIC_API_KEY=$(printf %q "${ANTHROPIC_API_KEY:-}") OPENAI_API_KEY=$(printf %q "${OPENAI_API_KEY:-}")" \
        "bash deploy.sh $(printf '%q ' "$@")"
fi

DIR="$HOME/sandbox"; IMAGE=tomp32/agent-sandbox:cpu; DOMAIN=""; ARGS=()
while [ $# -gt 0 ]; do
    case "$1" in
        --headless) IMAGE=tomp32/agent-sandbox:cpu-headless ;;
        --dir) DIR="$2"; shift ;;
        --domain) DOMAIN="$2"; shift ;;
        -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
        *) ARGS+=("$1") ;;
    esac
    shift
done
SUDO=""; [ "$(id -u)" = 0 ] || SUDO=sudo

command -v python3 >/dev/null && command -v curl >/dev/null || { $SUDO apt-get update -q; $SUDO apt-get install -y -q python3 curl; }
command -v docker >/dev/null || { echo "Installing Docker..."; curl -fsSL https://get.docker.com | $SUDO sh; }
docker info >/dev/null 2>&1 || export SANDBOX_DOCKER="sudo docker"     # this user is not in the docker group
if command -v ufw >/dev/null && grep -q "Status: active" <<<"$($SUDO ufw status 2>/dev/null)"; then $SUDO ufw allow 80,443/tcp; fi

CTL="$HERE/sandboxctl"
[ -f "$CTL" ] || { CTL="$HOME/sandboxctl"; curl -fsSL -o "$CTL" "$RELEASE/sandboxctl"; }

if [ -z "$DOMAIN" ]; then                          # no domain: the public address and a local CA
    DOMAIN="$(curl -4fsS --max-time 10 https://api.ipify.org || hostname -I | cut -d' ' -f1)"
    ARGS+=(--local-ca)
    echo "No --domain: the sandbox will be at https://$DOMAIN with a certificate of its own CA."
fi
python3 "$CTL" init "$DIR" --domain "$DOMAIN" --image "$IMAGE" --start "${ARGS[@]}"

PORT="$(sed -n 's/^HTTPS_PORT=//p' "$DIR/.env")"
for _ in $(seq 30); do curl -ksf -o /dev/null "https://127.0.0.1:$PORT/healthz" && break; sleep 2; done   # the proxy's certificate
echo
python3 "$CTL" connect "$DIR" --show | sed -n '1,/^Any MCP client/p'
echo "Check it:   python3 $CTL test $DIR --quick      (then without --quick: ten jobs for the agent inside)"
echo "Stop it:    python3 $CTL stop $DIR              Start it again:  python3 $CTL start $DIR"
if [ -f "$DIR/local-ca.pem" ]; then
    echo "Its certificate comes from its own CA: copy $DIR/local-ca.pem to your computer and give it to the client"
    echo "(Claude Code: NODE_EXTRA_CA_CERTS=local-ca.pem claude)."
fi
