import json
import os
import time
from pathlib import Path
from typing import ClassVar, cast

from ..common import Document, atomic_json, documents, iso_timestamp
from .models import AgentKind, TokenRecord
from .usage import Reports


class AgentUsage:
    """Reads the session files Claude Code and Codex write in the sandbox's home and keeps one record per model
    request (tokens by kind, model, session) in agents/. Incremental: each file is read from where it was left."""

    ROOTS: ClassVar[dict[str, str]] = {
        "claude": ".claude/projects",
        "codex": ".codex/sessions",
    }

    def __init__(self, monitor: Reports, home: str | Path | None = None, store: str | Path | None = None) -> None:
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

    def save(self) -> None:
        atomic_json(self.state_path, self.files)

    def emit(self, recs: list[TokenRecord]) -> None:
        if not recs:
            return
        by_day: dict[str, list[TokenRecord]] = {}
        for r in recs:
            by_day.setdefault(time.strftime("agents-%Y%m%d.jsonl", time.localtime(r.t)), []).append(r)
        for name, rs in by_day.items():
            with (self.dir / name).open("a", encoding="utf-8") as f:
                f.write("".join(json.dumps(r.document(), ensure_ascii=False) + "\n" for r in rs))
        self.records += len(recs)

    @staticmethod
    def when(stamp: object, default: float) -> float:
        try:
            return iso_timestamp(stamp)
        except (ValueError, TypeError):
            return default

    def claude_line(self, e: Document, st: Document, rel: str) -> TokenRecord | None:
        msg = e.get("message") if isinstance(e, dict) else None
        if e.get("type") != "assistant" or not isinstance(msg, dict) or not isinstance(msg.get("usage"), dict):
            return None
        mid = msg.get("id") or e.get("requestId")
        seen = st.setdefault("seen", [])
        if mid and mid in seen:  # one line per content block, same usage on each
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
            t=round(self.when(e.get("timestamp"), time.time()), 3),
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

    def codex_line(self, e: Document, st: Document, rel: str) -> TokenRecord | None:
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
            return None  # the same count repeated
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
        stamp = round(self.when(e.get("timestamp"), time.time()), 3)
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

    def poll(self) -> None:
        recs = []
        for agent, sub in self.ROOTS.items():
            root = self.home / sub
            for folder, _dirs, names in os.walk(root):
                for n in names:
                    if not n.endswith(".jsonl"):
                        continue
                    path = Path(folder) / n
                    rel = os.path.relpath(path, self.home)
                    try:
                        sz = path.stat()
                    except OSError:
                        continue
                    st = self.files.get(rel)
                    if st is None or st.get("ino") != sz.st_ino or sz.st_size < st.get("pos", 0):
                        st = self.files[rel] = {"ino": sz.st_ino, "pos": 0}
                    if sz.st_size == st["pos"]:
                        continue
                    try:
                        with path.open("rb") as f:
                            f.seek(st["pos"])
                            data = f.read()
                    except OSError:
                        continue
                    end = data.rfind(b"\n") + 1  # whole lines only; the rest next time
                    st["pos"] += end
                    for e in documents(data[:end].splitlines()):
                        r = self.claude_line(e, st, rel) if agent == "claude" else self.codex_line(e, st, rel)
                        if r:
                            recs.append(r)
        self.emit(recs)
        if recs or not self.state_path.exists():
            self.save()
