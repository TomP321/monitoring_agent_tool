"""Which AI agent is behind this process (stdlib only, cheap: used by hooks on every prompt and tool call).

The answer is a small dict {"kind": "claude" | "codex" | "opencode" | "other", "key": "<kind>:<pid of the agent
process>"}.
The MCP server, the hooks and shell commands started by the same agent all descend from the same agent
process, so they produce the same key: that is how the daemon knows that a "turn finished" hook belongs to the
agent that was moving the mouse a moment ago.
"""

import os

KINDS = ("claude", "codex", "opencode", "other")
NAMED = KINDS[:-1]                   # the agents recognised by the name of their process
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
    if "opencode" in names:              # the command and its background server are the same program
        return "opencode"
    if names & set(_RUNTIMES) or comm == "MainThread":      # agents shipped as a JavaScript package
        script = next((a for a in argv[1:] if not a.startswith("-")), "").lower()
        if "claude" in script:
            return "claude"
        if "codex" in script:
            return "codex"
        if "opencode" in script:
            return "opencode"
    return None


def from_name(name):
    """Agent kind suggested by a free-form client name (e.g. MCP clientInfo.name), or None."""
    name = (name or "").lower()
    for kind in ("opencode", "claude", "codex"):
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


def _boot_time():
    try:
        with open("/proc/stat", encoding="ascii", errors="replace") as f:
            for line in f:
                if line.startswith("btime "):
                    return float(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


def _started(pid, boot=None):
    """Epoch time at which a process started, or None."""
    boot = _boot_time() if boot is None else boot
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            stat = f.read().decode("utf-8", "replace")
        ticks = int(stat[stat.rfind(")") + 2:].split()[19])
        return boot + ticks / os.sysconf("SC_CLK_TCK") if boot is not None else None
    except (OSError, ValueError, IndexError):
        return None


def scan(known=()):
    """Agent processes running now: {key: {"kind", "key", "pid", "parent", "cwd", "started"}}.

    A process tree may hold several processes that look like the same agent (a launcher and the real one, or
    helpers the agent starts under its own name). Hooks name the one nearest to them, so within such a chain
    the keys in `known` (agents that have already reported something) win; when none is known, the outermost
    process stands for the chain."""
    found = {}
    try:
        names = os.listdir("/proc")
    except OSError:
        return {}
    for name in names:
        if not name.isdigit():
            continue
        pid = int(name)
        try:
            with open(f"/proc/{pid}/comm", "rb") as f:
                comm = f.read().decode("utf-8", "replace").strip()
        except OSError:
            continue
        if comm not in NAMED and comm != "MainThread" and comm not in _RUNTIMES:
            continue
        info = _proc(pid)
        if info is None:
            continue
        kind = _classify(info[1], info[2])
        if kind == "opencode" and f"opencode:{pid}" not in known and "serve" not in info[2][1:]:
            continue          # a client of OpenCode's background server (`opencode run`, the TUI): the server is the agent
        if kind:
            found[pid] = (kind, info[0])
    known, boot, out = set(known), _boot_time(), {}

    def agent_above(pid):
        """Nearest ancestor of `pid` that is itself an agent process: (pid, kind) or None."""
        for _ in range(16):
            info = found.get(pid)
            ppid = info[1] if info else (_proc(pid) or (0,))[0]
            if not isinstance(ppid, int) or ppid <= 1:
                return None
            if ppid in found:
                return ppid, found[ppid][0]
            pid = ppid
        return None

    above = {pid: agent_above(pid) for pid in found}
    for pid, (kind, _ppid) in found.items():
        key = f"{kind}:{pid}"
        if key not in known:
            # same-kind relatives: hidden when one of them is known, or when this is not the outermost
            chain, up = [], above[pid]
            while up and up[1] == kind:
                chain.append(up[0])
                up = above.get(up[0])
            below = [p for p in found if p != pid and found[p][0] == kind and _in_chain(p, pid, above, kind)]
            if chain or any(f"{kind}:{p}" in known for p in below):
                continue
        parent = above[pid]
        while parent and parent[1] == kind and f"{kind}:{parent[0]}" not in known:
            parent = above.get(parent[0])
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            cwd = None
        out[key] = {"kind": kind, "key": key, "pid": pid, "cwd": cwd, "started": _started(pid, boot),
                    "parent": f"{parent[1]}:{parent[0]}" if parent and f"{parent[1]}:{parent[0]}" != key else None}
    return out


def _in_chain(pid, top, above, kind):
    """True when `top` is reached from `pid` going up through agent processes of the same kind only."""
    up = above.get(pid)
    while up and up[1] == kind:
        if up[0] == top:
            return True
        up = above.get(up[0])
    return False
