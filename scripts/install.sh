#!/usr/bin/env bash
# Install pcctl on this GNOME/Wayland desktop, or update it: get the sources, then `pcctl ensure`
# (command, daemon, registration in Claude Code and Codex). No root, no pip.
#
#   curl -fsSL https://github.com/TomP321/monitoring_agent_tool/releases/latest/download/install.sh | bash
#   bash scripts/install.sh    # from a checkout: installs that checkout
#
# PCCTL_DIR chooses where the sources go (default ~/.local/share/pcctl).
set -euo pipefail
REPO=https://github.com/TomP321/monitoring_agent_tool
DIR="${PCCTL_DIR:-$HOME/.local/share/pcctl}"
SRC="${BASH_SOURCE[0]:-}"

if [ "$(uname -s)" != Linux ]; then
    echo "install.sh: pcctl runs only on Linux with a GNOME desktop on Wayland, not on $(uname -s)." >&2
    echo "On this machine use the sandbox: $REPO/tree/main/sandbox" >&2
    exit 1
fi
for tool in git python3; do
    command -v "$tool" >/dev/null || { echo "install.sh: $tool is missing: install it and run this again" >&2; exit 1; }
done
python3 -c 'import gi' 2>/dev/null || {
    echo "install.sh: Python cannot import gi (PyGObject). pcctl needs a GNOME desktop: on Ubuntu, sudo apt install python3-gi" >&2
    exit 1
}
case "${XDG_CURRENT_DESKTOP:-}:${XDG_SESSION_TYPE:-}" in
    *GNOME*:wayland) ;;
    *) echo "install.sh: this is not a GNOME session on Wayland: pcctl will install, but screen and input need one" >&2 ;;
esac

if [ -n "$SRC" ] && [ -x "$(dirname "$SRC")/../bin/pcctl" ]; then
    DIR="$(cd "$(dirname "$SRC")/.." && pwd)"              # run from a checkout: install that one
elif [ -d "$DIR/.git" ]; then
    git -C "$DIR" pull --ff-only
else
    git clone "$REPO" "$DIR"
fi

"$DIR/bin/pcctl" ensure || { echo "install.sh: pcctl ensure reported problems (see above); fix them and run this again" >&2; exit 1; }
"$DIR/bin/pcctl" doctor || true
echo
echo "Installed from $DIR. Try: pcctl screenshot -o /tmp/s.png; pcctl agents; pcctl panel"
echo "Claude Code and Codex get it as the MCP server \`pc\` at their next start."
