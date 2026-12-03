"""Follow one task turn without a desktop."""

import contextlib
import json
import os
import sys
import time
from pathlib import Path
from typing import cast

from .rendering import BLUE, BOLD, CYAN, DIM, GREEN, RED, RESET, Wire, claude_event, codex_event, say, width


def header(d: str | Path, n: int) -> str:
    """Print the task and turn metadata."""
    try:
        with (Path(d) / "task.json").open(encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        meta = {}
    turn: Wire = next((t for t in meta.get("turns") or [] if t.get("n") == n), {})
    agent = meta.get("agent") or "?"
    print(f"{BOLD}{BLUE}{'━' * width()}{RESET}")
    folder_name = os.path.basename(d)  # noqa: PTH119 - preserve trailing-slash behavior
    print(
        f"{BOLD}{BLUE}Task {meta.get('id') or folder_name} · message {n} · {agent}"
        f"{' · ' + meta['model'] if meta.get('model') else ''}{RESET}"
    )
    print(f"{BOLD}{BLUE}{'━' * width()}{RESET}")
    say(turn.get("message") or "", CYAN)
    for f in turn.get("files_in") or []:
        print(f"{CYAN}  📎 {f}{RESET}")
    print()
    return cast(str, agent)


def follow(d: str | Path, n: int, linger: float = 20.0, poll: float = 0.3) -> int:
    """Print turn n of task folder d as it is written, until the agent's process ends."""
    agent = header(d, n)
    handler = codex_event if agent == "codex" else claude_event
    out, done_file = Path(d) / f"turn-{n}.out", Path(d) / f"turn-{n}.exit"
    state: Wire = {}
    pos, buf = 0, ""
    while True:
        finished = done_file.exists()
        try:
            with out.open(encoding="utf-8", errors="replace") as f:
                f.seek(pos)
                chunk = f.read()
                pos = f.tell()
        except OSError:
            chunk = ""
        buf += chunk
        *lines, buf = buf.split("\n")
        for line in lines:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            with contextlib.suppress(Exception):
                handler(e, state)
        sys.stdout.flush()
        if finished and not chunk:
            break
        time.sleep(poll)
    try:
        with done_file.open(encoding="utf-8") as f:
            code = f.read().strip()
    except OSError:
        code = "?"
    if code != "0":
        say(f"■ the agent exited with code {code}", RED)
    out_dir = Path(d) / "out"
    files = sorted(p.name for p in out_dir.iterdir()) if out_dir.is_dir() else []
    if files:
        print(f"\n{BOLD}Files for the requester (out/):{RESET}")
        for name in files:
            print(f"  {GREEN}{name}{RESET}")
    if linger > 0:
        print(f"\n{DIM}This window closes in {linger:.0f} s.{RESET}")
        sys.stdout.flush()
        time.sleep(linger)
    return 0
