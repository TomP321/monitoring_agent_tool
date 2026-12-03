"""Incremental agent token usage records."""

import json
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import cast

from ..common import Document, atomic_json, documents, iso_timestamp
from .context import Monitor
from .models import AgentKind, TokenRecord

ROOTS: Mapping[str, str] = MappingProxyType({"claude": ".claude/projects", "codex": ".codex/sessions"})


@dataclass(init=False)
class AgentUsage:
    """Incremental positions and records for agent usage."""

    monitor: Monitor
    home: Path
    dir: Path
    state_path: Path
    files: Document
    records: int

    def __init__(self, monitor: Monitor, home: str | Path | None = None, store: str | Path | None = None) -> None:
        self.monitor = monitor
        self.home = Path(home or monitor.config.src)
        self.dir = Path(store or monitor.config.store) / "agents"
        self.dir.mkdir(exist_ok=True, parents=True)
        self.state_path = self.dir / ".state.json"
        try:
            with self.state_path.open(encoding="utf-8") as f:
                self.files = json.load(f)
        except (OSError, ValueError):
            self.files = {}
        self.records = 0


def save_agents(state: AgentUsage) -> None:
    """Save agent transcript positions."""
    atomic_json(state.state_path, state.files)


def emit_agents(state: AgentUsage, recs: list[TokenRecord]) -> None:
    """Append token records to daily record files."""
    if not recs:
        return
    by_day: dict[str, list[TokenRecord]] = {}
    for r in recs:
        by_day.setdefault(time.strftime("agents-%Y%m%d.jsonl", time.localtime(r.t)), []).append(r)
    for name, rs in by_day.items():
        with (state.dir / name).open("a", encoding="utf-8") as f:
            f.write("".join(json.dumps(r.document(), ensure_ascii=False) + "\n" for r in rs))
    state.records += len(recs)


def when(stamp: object, default: float) -> float:
    """Parse an optional timestamp."""
    try:
        return iso_timestamp(stamp)
    except (ValueError, TypeError):
        return default


def claude_line(state: AgentUsage, e: Document, st: Document, rel: str) -> TokenRecord | None:
    """Extract a token record from a Claude transcript line."""
    msg = e.get("message") if isinstance(e, dict) else None
    if e.get("type") != "assistant" or not isinstance(msg, dict) or not isinstance(msg.get("usage"), dict):
        return None
    mid = msg.get("id") or e.get("requestId")
    seen = st.setdefault("seen", [])
    if mid and mid in seen:
        return None
    if mid:
        seen.append(mid)
        del seen[:-300]
    u = msg["usage"]
    cc = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
    w1h = int(cc.get("ephemeral_1h_input_tokens") or 0)
    wtot = int(u.get("cache_creation_input_tokens") or 0)
    if msg.get("model") == "<synthetic>":
        return None
    return TokenRecord(
        t=round(when(e.get("timestamp"), time.time()), 3),
        agent=AgentKind.CLAUDE,
        session=e.get("sessionId") or e.get("session_id"),
        model=msg.get("model"),
        input=int(u.get("input_tokens") or 0),
        cache_read=int(u.get("cache_read_input_tokens") or 0),
        cache_write_5m=max(wtot - w1h, 0),
        cache_write_1h=w1h,
        output=int(u.get("output_tokens") or 0),
        file=rel,
    )


def codex_line(state: AgentUsage, e: Document, st: Document, rel: str) -> TokenRecord | None:
    """Extract a token record from a Codex transcript line."""
    p = cast(Document, e["payload"]) if isinstance(e.get("payload"), dict) else {}
    kind = e.get("type")
    if kind == "session_meta":
        st["session"] = p.get("id") or p.get("session_id")
        return None
    if kind == "turn_context" and p.get("model"):
        st["model"] = p["model"]
        return None
    if p.get("type") != "token_count" or not isinstance(p.get("info"), dict):
        return None
    tot = p["info"].get("total_token_usage") or {}
    last = st.get("total") or {}
    if int(tot.get("total_tokens") or 0) <= int(last.get("total_tokens") or 0):
        return None
    d = {
        k: int(tot.get(k) or 0) - int(last.get(k) or 0)
        for k in (
            "input_tokens",
            "cached_input_tokens",
            "cache_write_input_tokens",
            "output_tokens",
            "reasoning_output_tokens",
        )
    }
    st["total"] = {k: tot.get(k) for k in tot}
    stamp = round(when(e.get("timestamp"), time.time()), 3)
    rl = cast(Document, p["rate_limits"]) if isinstance(p.get("rate_limits"), dict) else {}
    limits = {
        k: {
            "used_pct": v.get("used_percent"),
            "window_min": v.get("window_minutes"),
            "resets_at": v.get("resets_at"),
        }
        for k, v in rl.items()
        if isinstance(v, dict) and v.get("used_percent") is not None
    }
    return TokenRecord(
        t=stamp,
        agent=AgentKind.CODEX,
        session=st.get("session"),
        model=st.get("model"),
        input=max(d["input_tokens"] - d["cached_input_tokens"], 0),
        cache_read=d["cached_input_tokens"],
        cache_write_5m=d["cache_write_input_tokens"],
        cache_write_1h=0,
        output=d["output_tokens"],
        reasoning=d["reasoning_output_tokens"],
        file=rel,
        limits=limits,
    )


def poll_agents(state: AgentUsage) -> None:
    """Mirror incremental token records."""
    recs = []
    for agent, sub in ROOTS.items():
        root = state.home / sub
        for folder, unused_dirs, names in os.walk(root):
            for n in names:
                if not n.endswith(".jsonl"):
                    continue
                path = Path(folder) / n
                rel = os.path.relpath(path, state.home)
                try:
                    sz = path.stat()
                except OSError:
                    continue
                st = state.files.get(rel)
                if st is None or st.get("ino") != sz.st_ino or sz.st_size < st.get("pos", 0):
                    st = state.files[rel] = {"ino": sz.st_ino, "pos": 0}
                if sz.st_size == st["pos"]:
                    continue
                try:
                    with path.open("rb") as f:
                        f.seek(st["pos"])
                        contents = f.read()
                except OSError:
                    continue
                end = contents.rfind(b"\n") + 1
                st["pos"] += end
                for e in documents(contents[:end].splitlines()):
                    r = claude_line(state, e, st, rel) if agent == "claude" else codex_line(state, e, st, rel)
                    if r:
                        recs.append(r)
    emit_agents(state, recs)
    if recs or not state.state_path.exists():
        save_agents(state)
