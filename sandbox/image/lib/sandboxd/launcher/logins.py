import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..common import Document
from .containers import Containers
from .context import WorkerState, say

LOGINS: tuple[tuple[str, Callable[[Document], Any]], ...] = (
    (".claude/.credentials.json", lambda d: (d.get("claudeAiOauth") or {}).get("expiresAt") or 0),
    (".codex/auth.json", lambda d: str(d.get("last_refresh") or "")),
)
CLAUDE_ACCOUNT_KEYS = ("oauthAccount", "userID", "hasCompletedOnboarding", "lastOnboardingVersion")


def read_json(path: str | Path) -> Document | None:
    try:
        with Path(path).open(encoding="utf-8") as f:
            doc = json.load(f)
        return doc if isinstance(doc, dict) else None
    except (OSError, ValueError):
        return None


class Logins(Containers):
    def write_owned(self, path: Path, data: bytes, mode: int = 0o600) -> None:
        path.parent.mkdir(exist_ok=True, parents=True)
        for folder in (path.parent, path.parent.parent):
            try:
                if str(folder).startswith((self.config.workers, self.config.main_home)):
                    os.chown(folder, self.config.uid, self.config.gid)
            except OSError:
                pass
        tmp = path.with_name(path.name + ".launcher-tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chown(tmp, self.config.uid, self.config.gid)
        tmp.replace(path)

    def homes(self) -> list[Path]:
        """The homes that hold logins: the sandbox's and those of the running workers."""
        out = [Path(self.config.main_home)] if Path(self.config.main_home).is_dir() else []
        with self.lock:
            running = [tid for tid, st in self.running.items() if st == WorkerState.RUNNING]
        out += [Path(self.config.workers) / tid for tid in running]
        return out

    def sync_logins(self) -> None:
        """The newest copy of each renewable login goes to every home that has an older one."""
        for rel, newness in LOGINS:
            copies = []
            for h in self.homes():
                p = h / rel
                doc = read_json(p)
                if doc is not None:
                    try:
                        with p.open("rb") as f:
                            copies.append((newness(doc), p, f.read()))
                    except OSError:
                        pass
            if len(copies) < 2:
                continue
            best = max(copies, key=lambda c: c[0])
            for key, p, data in copies:
                if key < best[0] and data != best[2]:
                    try:
                        self.write_owned(p, best[2])
                        say(
                            f"login {rel}: renewed copy taken to {str(p).split('/')[1] if str(p).startswith(self.config.main_home) else os.path.relpath(p, self.config.workers)}"
                        )
                    except OSError as e:
                        say(f"cannot update {p}: {e}")

    def prepare_home(self, tid: str) -> Path:
        """The worker's home: created the first time (the image's skeleton and the logins of the sandbox), kept
        as it is afterwards (a reply continues the same agent conversation)."""
        home = Path(self.config.workers) / tid
        first = not home.is_dir()
        home.mkdir(exist_ok=True, parents=True)
        os.chown(home, self.config.uid, self.config.gid)
        if not self.is_session(tid):
            (home / "work" / "tasks" / tid).mkdir(exist_ok=True, parents=True)  # the mount point of its task
            for folder in (
                home / "work",
                home / "work" / "tasks",
                home / "work" / "tasks" / tid,
            ):
                os.chown(folder, self.config.uid, self.config.gid)
        if first:
            for n in [entry.name for entry in Path("/etc/skel").iterdir()]:
                src = Path("/etc/skel") / n
                if src.is_file():
                    with src.open("rb") as f:
                        self.write_owned(home / n, f.read(), 0o644)
            main_claude = read_json(Path(self.config.main_home) / ".claude.json") or {}
            account = {k: main_claude[k] for k in CLAUDE_ACCOUNT_KEYS if k in main_claude}
            account["hasCompletedOnboarding"] = True
            self.write_owned(home / ".claude.json", json.dumps(account, indent=2).encode())
        for rel, newness in LOGINS:  # always: the newest login, also for a later reply
            src, dst = Path(self.config.main_home) / rel, home / rel
            a, b = read_json(src), read_json(dst)
            if a is not None and (b is None or newness(a) > newness(b)):
                with src.open("rb") as f:
                    self.write_owned(dst, f.read())
        return home

    def sync_logins_from(self, tid: str) -> None:
        """A worker about to go: a login it renewed goes back to the sandbox's home."""
        for rel, newness in LOGINS:
            src, dst = Path(self.config.workers) / tid / rel, Path(self.config.main_home) / rel
            a, b = read_json(src), read_json(dst)
            if a is not None and b is not None and newness(a) > newness(b):
                with src.open("rb") as f:
                    self.write_owned(dst, f.read())
                say(f"login {rel}: renewed by {tid}, kept")
