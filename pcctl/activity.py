"""Translate agent hook events into redacted journal records."""

import os
import re
import time

type Wire = dict[str, object]

TEXT_LIMIT = 500
EVENTS = ("session-start", "prompt", "pre-tool", "post-tool", "tool-failed", "stop", "notify", "session-end")
# Notifications that mean "the agent cannot go on without the user" (the others are informational).
BLOCKING_NOTIFICATIONS = ("permission_prompt", "elicitation_dialog", "elicitation")

SECRETS = (
    # Retain known token prefixes so the kind remains visible.
    (
        re.compile(
            r"\b(gh[pousr]_|github_pat_|sk-ant-|sk-proj-|sk-|xox[baprs]-|glpat-|AKIA|hf_|npm_)"
            r"[A-Za-z0-9_\-]{16,}"
        ),
        r"\1[redacted]",
    ),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}"), "[redacted jwt]"),
    (re.compile(r"(?i)\b(authorization\s*:\s*(?:bearer|basic|token)\s+)[^\s'\"]+"), r"\1[redacted]"),
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9_\-\.=]{16,}"), r"\1[redacted]"),
    (
        re.compile(
            r"(?i)\b([a-z0-9_\-]*(?:password|passwd|secret|token|api[_\-]?key)[a-z0-9_\-]*\s*[=:]\s*)"
            r"(['\"]?)(?!\$|\[redacted)[^\s'\"&;|]{4,}"
        ),
        r"\1\2[redacted]",
    ),
    (re.compile(r"(://[^\s/:@'\"]+:)[^\s/@'\"]+@"), r"\1[redacted]@"),
)


# A "prompt" the harness wrote, not the user: the result of a background task, a reminder, a local command.
AUTOMATIC = re.compile(r"\s*<(task-notification|system-reminder|agent-message|local-command-[a-z]+|command-name)\b")


def redact(text: object) -> str:
    """Blank out what looks like a credential: commands and prompts are kept in a file in the user's home."""
    text = str(text)
    for pattern, repl in SECRETS:
        text = pattern.sub(repl, text)
    return text


def clip(text: object, limit: int = TEXT_LIMIT) -> str:
    """Clip text to the specified length."""
    text = str(text)
    return text if len(text) <= limit else text[:limit] + "…"


def line_count(text: object) -> int:
    """Count lines, excluding the empty line after a trailing newline."""
    text = str(text or "")
    return text.count("\n") + (1 if text and not text.endswith("\n") else 0)


def absolute_path(path: object, cwd: object) -> str:
    """Resolve a reported relative path against the agent working directory."""
    path = str(path or "")
    if path and cwd and not path.startswith("/"):
        return os.path.normpath(os.path.join(cwd, path))  # type: ignore[call-overload, no-any-return]  # noqa: PTH118
    return path


def patch_delta(tool_input: Wire, response: object) -> tuple[int, int]:
    """Lines added and removed by an edit: from the patch the agent reports, else from the strings it sent."""
    hunks = response.get("structuredPatch") if isinstance(response, dict) else None
    if isinstance(hunks, list) and hunks:
        add: int = 0
        rem: int = 0
        for h in hunks:
            for line in (h.get("lines") or []) if isinstance(h, dict) else []:
                add += str(line).startswith("+")
                rem += str(line).startswith("-")
        return add, rem
    reported_edits = tool_input.get("edits")
    edits = reported_edits if isinstance(reported_edits, list) else [tool_input]
    add = sum(line_count(e.get("new_string")) for e in edits if isinstance(e, dict))
    rem = sum(line_count(e.get("old_string")) for e in edits if isinstance(e, dict))
    return add, rem


def parse_patch(text: object, cwd: object = None) -> list[Wire]:
    """Files touched by a Codex `apply_patch` envelope: [{"path", "kind", "add", "del", "to"?}]."""
    out: list[Wire] = []
    cur: Wire | None = None
    for line in str(text or "").splitlines():
        m = re.match(r"\*\*\* (Add|Update|Delete) File: (.+)", line)
        if m:
            cur = {
                "path": absolute_path(m.group(2).strip(), cwd),
                "kind": {"Add": "create", "Update": "edit", "Delete": "delete"}[m.group(1)],
                "add": 0,
                "del": 0,
            }
            out.append(cur)
        elif cur is not None and line.startswith("*** Move to: "):
            cur["to"] = absolute_path(line[13:].strip(), cwd)
        elif cur is not None and line.startswith("+") and not line.startswith("+++"):
            assert isinstance(cur["add"], int)
            cur["add"] += 1
        elif cur is not None and line.startswith("-") and not line.startswith("---"):
            assert isinstance(cur["del"], int)
            cur["del"] += 1
    return out


def command_text(tool_input: Wire) -> str | None:
    """Extract the reported shell command."""
    cmd = tool_input.get("command", tool_input.get("cmd"))
    if isinstance(cmd, (list, tuple)):  # ["bash", "-lc", "the command"]
        cmd = cmd[-1] if len(cmd) >= 3 and cmd[1] in ("-lc", "-c") else " ".join(map(str, cmd))
    return None if cmd is None else str(cmd)


def tool_ops(data: Wire, *, text: bool = True) -> list[Wire]:
    """Translate one reported tool call, excluding requests the daemon records."""
    name = str(data.get("tool_name") or "")
    supplied = data.get("tool_input")
    ti: Wire = supplied if isinstance(supplied, dict) else {}
    resp = data.get("tool_response")
    cwd = data.get("cwd")

    low = name.lower()
    if not name or low.startswith(("mcp__pc__", "pc.")):
        return []
    cmd = command_text(ti) if low in ("bash", "shell", "exec", "exec_command", "local_shell", "unified_exec") else None
    if cmd is not None:
        if cmd.lstrip().startswith("*** Begin Patch") or ("apply_patch" in cmd[:40] and "*** Begin Patch" in cmd):
            files = parse_patch(cmd, cwd)
            if files:
                return [{"op": "edit", "d": f} for f in files]
        d: Wire = {"chars": len(cmd)}
        if text:
            d["cmd"] = clip(redact(cmd))
            if ti.get("description"):
                d["desc"] = clip(ti["description"], 160)
        if ti.get("run_in_background"):
            d["bg"] = True
        if isinstance(resp, dict) and resp.get("interrupted"):
            d["interrupted"] = True
        return [{"op": "shell", "d": d}]
    if low in ("apply_patch", "applypatch"):
        files = parse_patch(ti.get("patch") or ti.get("input") or command_text(ti) or "", cwd)
        return [{"op": "edit", "d": f} for f in files] or [{"op": "tool", "d": {"name": name}}]
    if low in ("edit", "multiedit", "write", "notebookedit"):
        path = absolute_path(
            ti.get("file_path") or ti.get("filePath") or ti.get("notebook_path") or ti.get("path"), cwd
        )

        def first(*keys: str) -> object:
            return next((ti[k] for k in keys if ti.get(k) is not None), None)

        if "old_string" not in ti and first("oldString", "old_text", "oldText") is not None:  # other spellings
            ti = dict(
                ti,
                old_string=first("oldString", "old_text", "oldText"),
                new_string=first("newString", "new_text", "newText") or "",
            )
        if low == "write":
            created = isinstance(resp, dict) and resp.get("type") == "create"
            d = {"path": path, "kind": "create" if created else "write", "add": line_count(ti.get("content"))}
        elif low == "notebookedit":
            d = {"path": path, "kind": "notebook"}
        else:
            add, rem = patch_delta(ti, resp)
            d = {"path": path, "kind": "edit", "add": add, "del": rem}
        return [{"op": "edit", "d": d}]
    if low == "read":
        return [
            {
                "op": "read",
                "d": {"path": absolute_path(ti.get("file_path") or ti.get("filePath") or ti.get("path"), cwd)},
            }
        ]
    if low in ("grep", "glob"):
        d = {"tool": name, "pattern": clip(ti.get("pattern") or "", 200)}
        if ti.get("path"):
            d["path"] = absolute_path(ti["path"], cwd)
        return [{"op": "search", "d": d}]
    if low in ("webfetch", "web_fetch"):
        return [{"op": "web", "d": {"url": clip(redact(ti.get("url") or ""), 300)}}]
    if low in ("websearch", "web_search"):
        return [{"op": "web", "d": {"query": clip(ti.get("query") or "", 200)}}]
    if low in ("agent", "task", "subagent"):
        d = {"type": str(ti.get("subagent_type") or ti.get("agent") or "")[:60]}
        if text and ti.get("description"):
            d["desc"] = clip(ti["description"], 160)
        return [{"op": "subagent", "d": d}]
    d = {"name": name[:120]}
    if text:  # the most telling argument, when there is a short one
        for key in ("skill", "query", "url", "path", "file_path", "name", "description", "prompt", "command", "code"):
            argument = ti.get(key)
            if isinstance(argument, str) and argument.strip():
                d["arg"] = clip(redact(" ".join(argument.split())), 160)
                break
    return [{"op": "tool", "d": d}]


def from_hook(event: str, data: object, *, text: bool = True) -> list[Wire]:
    """Translate a hook event into its wire operations."""
    data = data if isinstance(data, dict) else {}
    if event in ("pre-tool", "post-tool", "tool-failed"):
        ops = tool_ops(data, text=text)
        ms = data.get("duration_ms")
        for o in ops:
            if isinstance(ms, (int, float)) and event != "pre-tool":
                o["ms"] = int(ms)
            if event == "tool-failed":
                error = " ".join(str(data.get("error") or "failed").split())
                code = re.match(r"Exit code (\d+)", error)
                if code and o["op"] == "shell":
                    detail = o["d"]
                    assert isinstance(detail, dict)
                    detail["exit"] = int(code.group(1))
                    error = error[code.end() :].strip() or f"exit code {code.group(1)}"
                if data.get("is_interrupt"):
                    detail = o["d"]
                    assert isinstance(detail, dict)
                    detail["interrupted"] = True
                o["err"] = clip(redact(error), 300) if text else "failed"
        return ops
    if event == "prompt":
        prompt = str(data.get("prompt") or "")
        d: Wire = {"chars": len(prompt)}
        auto = AUTOMATIC.match(prompt)
        if auto:  # keep what it is about, not the markup around it
            d["auto"] = auto.group(1)
            summary = re.search(r"<summary>(.*?)</summary>", prompt, re.S)
            prompt = summary.group(1) if summary else re.sub(r"<[^>]{1,80}>", " ", prompt)
        if text:
            d["text"] = clip(redact(" ".join(prompt.split()) if auto else prompt))
        return [{"op": "prompt", "d": d}]
    if event == "stop":
        d = {}
        if text and data.get("last_assistant_message"):
            d["text"] = clip(redact(data["last_assistant_message"]), 300)
        return [{"op": "turn_end", "d": d}]
    if event == "session-start":
        return [{"op": "session_start", "d": {k: str(data[k])[:80] for k in ("source", "model") if data.get(k)}}]
    if event == "session-end":
        return [{"op": "session_end", "d": {"reason": str(data["reason"])[:80]} if data.get("reason") else {}}]
    if event == "notify":
        d = {"type": str(data.get("notification_type") or "")[:60]}
        if data.get("message"):
            d["message"] = clip(data["message"], 300)
        return [{"op": "waiting", "d": d}]
    return []


def make_entry(
    op: Wire,
    who: object = None,
    client: object = None,
    session: object = None,
    cwd: object = None,
    model: object = None,
    now: float | None = None,
) -> Wire:
    """A complete journal line for an operation produced by `from_hook`."""
    candidate = op.get("ms")
    ms = candidate if isinstance(candidate, (int, float)) else None
    started = (time.time() if now is None else now) - (ms or 0) / 1000
    e: Wire = {"t": round(started, 3), "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started))}
    if isinstance(who, dict) and who.get("kind"):
        e["agent"] = str(who["kind"])[:32]
        if who.get("key"):
            e["key"] = str(who["key"])[:64]
    if cwd:
        e["cwd"] = str(cwd)[:400]
    if client:
        e["client"] = str(client)[:120]
    if session:
        e["session"] = str(session)[:64]
    if model and op.get("op") == "session_start":
        e["model"] = str(model)[:80]
    e["op"] = str(op.get("op"))
    if op.get("d"):
        e["d"] = op["d"]
    if ms is not None:
        e["ms"] = int(ms)
    if op.get("err"):
        e["err"] = str(op["err"])[:500]
    return e
