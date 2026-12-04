#!/usr/bin/env bash
# Deploy an agent sandbox on a VPS without a graphics card: sandboxctl init and start, then checks and a summary.
set -euo pipefail

RELEASE=https://github.com/TomP321/monitoring_agent_tool/releases/latest/download
HERE="$(cd "$(dirname "$0")" && pwd)"

if [[ -t 1 ]]; then
    R=$'\033[0m'; B=$'\033[1m'; RED=$'\033[31m'; GRN=$'\033[32m'; YEL=$'\033[33m'; CYA=$'\033[36m'; MAG=$'\033[35m'
else
    R=""; B=""; RED=""; GRN=""; YEL=""; CYA=""; MAG=""
fi
sec()  { printf "\n%s── %s ──%s\n" "$B$CYA" "$1" "$R"; }
ok()   { printf "  %s✓%s %s\n" "$GRN" "$R" "$1"; }
inf()  { printf "  %s·%s %s\n" "$CYA" "$R" "$1"; }
wrn()  { printf "  %s!%s %s\n" "$YEL" "$R" "$1"; }
fail() { printf "  %s✗%s %s\n" "$RED" "$R" "$1" >&2; }

declare -a CHK_NAME=() CHK_STATUS=() CHK_DETAIL=()
add_chk() { CHK_NAME+=("$1"); CHK_STATUS+=("$2"); CHK_DETAIL+=("$3"); }

usage() {
    cat >&2 <<EOF
Usage: $0 [USER@VPS] [--domain D --email E] [--headless] [--dir DIR] [--no-test]
          [any option of sandboxctl init]

  USER@VPS        run it there from your computer (prepare the host with setup.sh as root first)
  --domain D      the sandbox's host name, with a Let's Encrypt certificate for --email E;
                  without it: the VPS's IP address and a certificate of the sandbox's own CA
  --headless      the image without the desktop (less memory, no screen video)
  --dir DIR       where the sandbox goes (default ~/sandbox)
  --no-test       skip sandboxctl test --quick at the end
  anything else goes to sandboxctl init (--claude api-key, --codex none, --name ...)

API keys for the agents, if you use them instead of subscriptions: export ANTHROPIC_API_KEY / OPENAI_API_KEY.
EOF
    exit "${1:-2}"
}

key_env() {
    printf 'ANTHROPIC_API_KEY=%q OPENAI_API_KEY=%q' "${ANTHROPIC_API_KEY:-}" "${OPENAI_API_KEY:-}"
}

is_zipapp() {
    [[ -f "$1" ]] && python3 -c 'import sys, zipfile; sys.exit(not zipfile.is_zipfile(sys.argv[1]))' "$1"
}

refuse_root() {
    fail "prepare the host with setup.sh as root, then deploy as riskapp"
    exit 1
}

# From your computer: copy deploy.sh and sandboxctl there to run the deployment on the VPS.
remote() {
    local target="$1"; shift
    [[ "${target%%@*}" != root ]] || refuse_root
    local files=("$0")
    is_zipapp "$HERE/sandboxctl" && files+=("$HERE/sandboxctl")
    scp -q "${files[@]}" "$target:"
    # shellcheck disable=SC2029
    exec ssh -t "$target" "$(key_env) bash deploy.sh $(printf '%q ' "$@")"
}

requirements() {
    sec "Requirements"
    if [[ "$(id -u)" == 10001 ]]; then
        ok "user $(id -un) (UID 10001)"
        add_chk "user" "PASS" "UID 10001"
    else
        wrn "files of the sandbox will belong to 10001, not to this user"
        add_chk "user" "WARN" "UID $(id -u), expected 10001"
    fi
    if docker info >/dev/null 2>&1; then
        ok "Docker $(docker version --format '{{.Server.Version}}')"
        add_chk "docker" "PASS" "reachable"
    else
        fail "$(id -un) cannot use Docker: prepare the host with setup.sh as root, then deploy as riskapp"
        add_chk "docker" "FAIL" "not reachable"
        return 1
    fi
    CTL="$HERE/sandboxctl"
    if ! is_zipapp "$CTL"; then
        CTL="$HOME/sandboxctl"
        if ! curl -fsSL -o "$CTL" "$RELEASE/sandboxctl"; then
            fail "cannot download sandboxctl from $RELEASE"
            add_chk "sandboxctl" "FAIL" "download"
            return 1
        fi
    fi
    ok "sandboxctl $(python3 "$CTL" --version | awk '{print $NF}') ($CTL)"
    add_chk "sandboxctl" "PASS" "$(python3 "$CTL" --version | awk '{print $NF}')"
}

sandbox() {
    sec "Sandbox in $DIR"
    if [[ -f "$DIR/compose.yaml" ]]; then
        inf "already deployed here: starting it (sandboxctl upgrade $DIR moves it to this release's images)"
        if python3 "$CTL" start "$DIR"; then add_chk "start" "PASS" "existing"; else add_chk "start" "FAIL" "see above"; return 1; fi
        return
    fi
    if [[ -z "$DOMAIN" ]]; then
        DOMAIN="$(curl -4fsS --max-time 10 https://api.ipify.org || hostname -I | cut -d' ' -f1)"
        INIT_ARGS+=(--local-ca)
        wrn "no --domain: https://$DOMAIN with a certificate of the sandbox's own CA"
    fi
    if python3 "$CTL" init "$DIR" --domain "$DOMAIN" --start "${INIT_ARGS[@]}"; then
        add_chk "init + start" "PASS" "$DOMAIN"
    else
        add_chk "init + start" "FAIL" "see above"
        return 1
    fi
}

checks() {
    sec "Checks"
    local port code=000
    port="$(sed -n 's/^HTTPS_PORT=//p' "$DIR/.env")"
    # the proxy makes its Diffie-Hellman parameters and certificate on its first start
    for ((try = 0; try < 150; try++)); do
        code="$(curl -ks -o /dev/null -w '%{http_code}' --max-time 5 "https://127.0.0.1:$port/healthz" || true)"
        [[ "$code" == 200 ]] && break
        sleep 2
    done
    if [[ "$code" == 200 ]]; then ok "https on port $port answers"; add_chk "https" "PASS" "200"
    else fail "https on port $port: HTTP $code"; add_chk "https" "FAIL" "HTTP $code"; fi
    local states bad
    if ! states="$(cd "$DIR" && docker compose ps --all --format '{{.Service}} {{.Status}}')"; then
        wrn "docker compose ps failed in $DIR"; add_chk "containers" "WARN" "unknown"
    fi
    bad="$(grep -iE 'restarting|exited|unhealthy|created' <<<"${states:-}" || true)"
    if [[ -n "${states:-}" && -z "$bad" ]]; then ok "every container up"; add_chk "containers" "PASS" "all up"
    elif [[ -z "${states:-}" ]]; then :
    else wrn "containers not well:"; while read -r line; do inf "$line"; done <<<"$bad"; add_chk "containers" "WARN" "$(wc -l <<<"$bad") not well"; fi
    if (( ! TEST )); then
        add_chk "test --quick" "WARN" "skipped"
        return
    fi
    local log="$DIR/deploy-test.log"
    if python3 "$CTL" test "$DIR" --quick >"$log" 2>&1; then
        ok "sandboxctl test --quick"; add_chk "test --quick" "PASS" "all good"
    else
        fail "sandboxctl test --quick:"; grep FAIL "$log" | sed 's/^/    /' >&2 || true
        add_chk "test --quick" "FAIL" "see $(basename "$log")"
    fi
}

connect() {
    sec "Connect"
    python3 "$CTL" connect "$DIR" --show | sed -n '1,/^Any MCP client/p'
    inf "stop: python3 $CTL stop $DIR   start: python3 $CTL start $DIR   ten jobs: python3 $CTL test $DIR"
    if [[ -f "$DIR/local-ca.pem" ]]; then
        inf "the certificate comes from the sandbox's CA: copy $DIR/local-ca.pem to your computer"
        inf "and give it to the client (Claude Code: NODE_EXTRA_CA_CERTS=local-ca.pem claude)"
    fi
}

summary() {
    local pass=0 warn=0 fails=0 st i col sym
    for st in "${CHK_STATUS[@]}"; do
        case "$st" in PASS) pass=$((pass + 1)) ;; WARN) warn=$((warn + 1)) ;; FAIL) fails=$((fails + 1)) ;; esac
    done
    echo
    printf "%s┌─ Deploy summary ──────────────────────────────────────┐%s\n" "$B$MAG" "$R"
    for i in "${!CHK_NAME[@]}"; do
        case "${CHK_STATUS[$i]}" in
            PASS) col="$GRN"; sym="✓" ;; WARN) col="$YEL"; sym="!" ;; *) col="$RED"; sym="✗" ;;
        esac
        printf "%s│%s %s%s%s %-16s %s%-5s%s %-28.28s %s│%s\n" "$B$MAG" "$R" "$col" "$sym" "$R" "${CHK_NAME[$i]}" \
            "$col" "${CHK_STATUS[$i]}" "$R" "${CHK_DETAIL[$i]}" "$B$MAG" "$R"
    done
    printf "%s├───────────────────────────────────────────────────────┤%s\n" "$B$MAG" "$R"
    printf "%s│%s pass: %s%-3d%s  warn: %s%-3d%s  fail: %s%-3d%s  time: %-14s %s│%s\n" "$B$MAG" "$R" \
        "$GRN" "$pass" "$R" "$YEL" "$warn" "$R" "$RED" "$fails" "$R" "$(($(date +%s) - T0)) s" "$B$MAG" "$R"
    printf "%s└───────────────────────────────────────────────────────┘%s\n" "$B$MAG" "$R"
    (( fails == 0 ))
}

main() {
    T0="$(date +%s)"
    if [[ "${1:-}" == *@* ]]; then remote "$@"; fi
    if [[ "${1:-}" != --help && "${1:-}" != -h && "$(id -u)" == 0 ]]; then refuse_root; fi
    DIR="$HOME/sandbox"; DOMAIN=""; TEST=1
    INIT_ARGS=()
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --dir) DIR="${2:?--dir needs a folder}"; shift ;;
            --domain) DOMAIN="${2:?--domain needs a name}"; shift ;;
            --no-test) TEST=0 ;;
            -h | --help) usage 0 ;;
            *) INIT_ARGS+=("$1") ;;
        esac
        shift
    done
    if requirements && sandbox; then
        checks
        connect
    fi
    summary
}

main "$@"
