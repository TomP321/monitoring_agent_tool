"""Which AI agent is behind this process (stdlib only, cheap: used by hooks on every prompt and tool call).

The answer is a small dict {"kind": "claude" | "codex" | "other", "key": "<kind>:<pid of the agent process>"}.
The MCP server, the hooks and shell commands started by the same agent all descend from the same agent
process, so they produce the same key: that is how the daemon knows that a "turn finished" hook belongs to the
agent that was moving the mouse a moment ago.
"""

import os

KINDS = ("claude", "codex", "other")
_RUNTIMES = ("node", "nodejs", "bun", "deno")


def _proc(pid):
    """(parent pid, command name, argv) of a process, or None when it is gone."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            stat = f.read().decode("utf-8", "replace")
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            argv = [a.decode("utf-8", "replace") for a in f.read().split(b"\0") if a]
    except OSError:
        return None
    # The command name is in parentheses and may itself contain spaces or parentheses.
    left, right = stat.find("("), stat.rfind(")")
    try:
        return int(stat[right + 2:].split()[1]), stat[left + 1:right], argv
    except (IndexError, ValueError):
        return None


def _classify(comm, argv):
    names = {comm, os.path.basename(argv[0]) if argv else ""}
    if "claude" in names:
        return "claude"
    if "codex" in names:                 # the main binary only: codex-* helpers have a codex parent
        return "codex"
    if names & set(_RUNTIMES) or comm == "MainThread":      # agents shipped as a JavaScript package
        script = next((a for a in argv[1:] if not a.startswith("-")), "").lower()
        if "claude" in script:
            return "claude"
        if "codex" in script:
            return "codex"
    return None


def from_name(name):
    """Agent kind suggested by a free-form client name (e.g. MCP clientInfo.name), or None."""
    name = (name or "").lower()
    for kind in ("claude", "codex"):
        if kind in name:
            return kind
    return None


def detect_pid(pid):
    """The nearest agent among a process and its ancestors, or None."""
    for _ in range(16):
        if not isinstance(pid, int) or pid <= 1:
            break
        info = _proc(pid)
        if info is None:
            break
        ppid, comm, argv = info
        kind = _classify(comm, argv)
        if kind:
            return {"kind": kind, "key": f"{kind}:{pid}"}
        pid = ppid
    return None


def detect(hint=None, fallback=None):
    """The nearest ancestor process that is an agent. `hint` is a client name used when the process tree does
    not tell (an agent we do not know by name); `fallback` is the kind to report when nothing matches."""
    found = detect_pid(os.getppid())
    if found:
        return found
    kind = from_name(hint) or fallback
    if kind:
        return {"kind": kind, "key": f"{kind}:{os.getppid()}"}
    return None
