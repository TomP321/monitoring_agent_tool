"""Recognize agents from their process ancestry."""

import os

type Identity = dict[str, str]
type ProcessRecord = dict[str, str | int | float | None]
type Process = tuple[int, str, list[str]]


KINDS = ("claude", "codex", "other")
NAMED = KINDS[:-1]  # the agents recognised by the name of their process
RUNTIMES = ("node", "nodejs", "bun", "deno")


def process(pid: int) -> Process | None:
    """Read a process or return None when it is gone."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as stream:  # noqa: PTH123 - avoid pathlib on the hook hot path
            stat = stream.read().decode("utf-8", "replace")
        with open(f"/proc/{pid}/cmdline", "rb") as stream:  # noqa: PTH123 - avoid pathlib on the hook hot path
            argv = [a.decode("utf-8", "replace") for a in stream.read().split(b"\0") if a]
    except OSError:
        return None
    # The command name is in parentheses and may itself contain spaces or parentheses.
    left, right = stat.find("("), stat.rfind(")")
    try:
        return int(stat[right + 2 :].split()[1]), stat[left + 1 : right], argv
    except (IndexError, ValueError):
        return None


def classify(comm: str, argv: list[str]) -> str | None:
    """Classify the executable or its script name."""
    names = {comm, argv[0].rsplit("/", 1)[-1] if argv else ""}
    if "claude" in names:
        return "claude"
    if "codex" in names:  # the main binary only: codex-* helpers have a codex parent
        return "codex"
    if names & set(RUNTIMES) or comm == "MainThread":  # agents shipped as a JavaScript package
        script = next((a for a in argv[1:] if not a.startswith("-")), "").lower()
        if "claude" in script:
            return "claude"
        if "codex" in script:
            return "codex"
    return None


def from_name(name: str | None) -> str | None:
    """Agent kind suggested by a free-form client name (e.g. MCP clientInfo.name), or None."""
    name = (name or "").lower()
    for kind in ("claude", "codex"):
        if kind in name:
            return kind
    return None


def detect_pid(pid: int) -> Identity | None:
    """The nearest agent among a process and its ancestors, or None."""
    for unused_depth in range(16):
        if not isinstance(pid, int) or pid <= 1:
            break
        info = process(pid)
        if info is None:
            break
        kind = classify(info[1], info[2])
        if kind:
            return {"kind": kind, "key": f"{kind}:{pid}"}
        pid = info[0]
    return None


def detect(hint: str | None = None, fallback: str | None = None) -> Identity | None:
    """Find the nearest agent ancestor or use a name or fallback hint."""
    found = detect_pid(os.getppid())
    if found:
        return found
    kind = from_name(hint) or fallback
    if kind:
        return {"kind": kind, "key": f"{kind}:{os.getppid()}"}
    return None


def boot_time() -> float | None:
    """Read the system boot timestamp."""
    from pathlib import Path

    try:
        with Path("/proc/stat").open(encoding="ascii", errors="replace") as f:
            for line in f:
                if line.startswith("btime "):
                    return float(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


def started(pid: int, boot: float | None = None) -> float | None:
    """Epoch time at which a process started, or None."""
    from pathlib import Path

    boot = boot_time() if boot is None else boot
    try:
        stat = Path(f"/proc/{pid}/stat").read_bytes().decode("utf-8", "replace")
        ticks = int(stat[stat.rfind(")") + 2 :].split()[19])
        return boot + ticks / os.sysconf("SC_CLK_TCK") if boot is not None else None
    except (OSError, ValueError, IndexError):
        return None


def scan(known: tuple[str, ...] | set[str] | list[str] = ()) -> dict[str, ProcessRecord]:
    """Report agent processes, preferring identities already observed by hooks."""
    from pathlib import Path

    found: dict[int, tuple[str, int]] = {}
    try:
        names = [path.name for path in Path("/proc").iterdir()]
    except OSError:
        return {}
    for name in names:
        if not name.isdigit():
            continue
        pid = int(name)
        try:
            comm = Path(f"/proc/{pid}/comm").read_bytes().decode("utf-8", "replace").strip()
        except OSError:
            continue
        if comm not in NAMED and comm != "MainThread" and comm not in RUNTIMES:
            continue
        info = process(pid)
        if info is None:
            continue
        kind = classify(info[1], info[2])
        if kind:
            found[pid] = (kind, info[0])
    known_keys, boot = set(known), boot_time()
    out: dict[str, ProcessRecord] = {}

    def agent_above(pid: int) -> tuple[int, str] | None:
        """Nearest ancestor of `pid` that is itself an agent process: (pid, kind) or None."""
        for unused_depth in range(16):
            info = found.get(pid)
            parent_process = process(pid) if info is None else None
            ppid = info[1] if info else parent_process[0] if parent_process else 0
            if not isinstance(ppid, int) or ppid <= 1:
                return None
            if ppid in found:
                return ppid, found[ppid][0]
            pid = ppid
        return None

    above = {pid: agent_above(pid) for pid in found}
    for pid, (kind, unused_parent) in found.items():
        key = f"{kind}:{pid}"
        if key not in known_keys:
            # same-kind relatives: hidden when one of them is known, or when this is not the outermost
            chain, up = [], above[pid]
            while up and up[1] == kind:
                chain.append(up[0])
                up = above.get(up[0])
            below = [p for p in found if p != pid and found[p][0] == kind and in_chain(p, pid, above, kind)]
            if chain or any(f"{kind}:{p}" in known_keys for p in below):
                continue
        parent = above[pid]
        while parent and parent[1] == kind and f"{kind}:{parent[0]}" not in known_keys:
            parent = above.get(parent[0])
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd")  # noqa: PTH115 - preserve raw link spelling
        except OSError:
            cwd = None
        out[key] = {
            "kind": kind,
            "key": key,
            "pid": pid,
            "cwd": cwd,
            "started": started(pid, boot),
            "parent": f"{parent[1]}:{parent[0]}" if parent and f"{parent[1]}:{parent[0]}" != key else None,
        }
    return out


def in_chain(pid: int, top: int, above: dict[int, tuple[int, str] | None], kind: str) -> bool:
    """Check whether the same-kind ancestry reaches top."""
    up = above.get(pid)
    while up and up[1] == kind:
        if up[0] == top:
            return True
        up = above.get(up[0])
    return False
