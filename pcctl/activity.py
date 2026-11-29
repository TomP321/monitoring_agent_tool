"""What an agent does outside pcctl, as its hooks tell it: shell commands, file changes, reads, searches,
web access, other tools, plus the prompts it receives, the end of its turns and the moments it waits for the
user. Claude Code and Codex share the hook contract (a JSON object on stdin), with small differences that are
absorbed here.

`from_hook(event, data)` turns one hook payload into journal operations `{"op", "d", "err", "ms"}` (see
journal.py for how they are rendered); `make_entry` completes one into a journal line. Pure functions,
standard library only: the hook process must start fast and never fail.
"""

import os
import re
import time

TEXT_LIMIT = 500
EVENTS = ("session-start", "prompt", "pre-tool", "post-tool", "tool-failed", "stop", "notify", "session-end")
# Notifications that mean "the agent cannot go on without the user" (the others are informational).
BLOCKING_NOTIFICATIONS = ("permission_prompt", "elicitation_dialog", "elicitation")

_SECRETS = (
    # well-known token shapes: keep the prefix so the line still says what kind of secret it was
    (re.compile(r"\b(gh[pousr]_|github_pat_|sk-ant-|sk-proj-|sk-|xox[baprs]-|glpat-|AKIA|hf_|npm_)"
                r"[A-Za-z0-9_\-]{16,}"), r"\1[redacted]"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}"), "[redacted jwt]"),
    (re.compile(r"(?i)\b(authorization\s*:\s*(?:bearer|basic|token)\s+)[^\s'\"]+"), r"\1[redacted]"),
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9_\-\.=]{16,}"), r"\1[redacted]"),
    (re.compile(r"(?i)\b([a-z0-9_\-]*(?:password|passwd|secret|token|api[_\-]?key)[a-z0-9_\-]*\s*[=:]\s*)"
                r"(['\"]?)(?!\$|\[redacted)[^\s'\"&;|]{4,}"), r"\1\2[redacted]"),
    (re.compile(r"(://[^\s/:@'\"]+:)[^\s/@'\"]+@"), r"\1[redacted]@"),
)


# A "prompt" the harness wrote, not the user: the result of a background task, a reminder, a local command.
_AUTOMATIC = re.compile(r"\s*<(task-notification|system-reminder|agent-message|local-command-[a-z]+|command-name)\b")


def redact(text):
    """Blank out what looks like a credential: commands and prompts are kept in a file in the user's home."""
    text = str(text)
    for pattern, repl in _SECRETS:
        text = pattern.sub(repl, text)
    return text


def clip(text, limit=TEXT_LIMIT):
    text = str(text)
    return text if len(text) <= limit else text[:limit] + "…"


def _lines(text):
    text = str(text or "")
    return text.count("\n") + (1 if text and not text.endswith("\n") else 0)


def _abs(path, cwd):
    path = str(path or "")
    return os.path.normpath(os.path.join(cwd, path)) if path and cwd and not os.path.isabs(path) else path


def _patch_delta(tool_input, response):
    """Lines added and removed by an edit: from the patch the agent reports, else from the strings it sent."""
    hunks = response.get("structuredPatch") if isinstance(response, dict) else None
    if isinstance(hunks, list) and hunks:
        add = rem = 0
        for h in hunks:
            for line in (h.get("lines") or []) if isinstance(h, dict) else []:
                add += str(line).startswith("+")
                rem += str(line).startswith("-")
        return add, rem
    edits = tool_input.get("edits") if isinstance(tool_input.get("edits"), list) else [tool_input]
    add = sum(_lines(e.get("new_string")) for e in edits if isinstance(e, dict))
    rem = sum(_lines(e.get("old_string")) for e in edits if isinstance(e, dict))
    return add, rem


def parse_patch(text, cwd=None):
    """Files touched by a Codex `apply_patch` envelope: [{"path", "kind", "add", "del", "to"?}]."""
    out, cur = [], None
    for line in str(text or "").splitlines():
        m = re.match(r"\*\*\* (Add|Update|Delete) File: (.+)", line)
        if m:
            cur = {"path": _abs(m.group(2).strip(), cwd),
                   "kind": {"Add": "create", "Update": "edit", "Delete": "delete"}[m.group(1)], "add": 0, "del": 0}
            out.append(cur)
        elif cur is not None and line.startswith("*** Move to: "):
            cur["to"] = _abs(line[13:].strip(), cwd)
        elif cur is not None and line.startswith("+") and not line.startswith("+++"):
            cur["add"] += 1
        elif cur is not None and line.startswith("-") and not line.startswith("---"):
            cur["del"] += 1
    return out


def _command(tool_input):
    cmd = tool_input.get("command", tool_input.get("cmd"))
    if isinstance(cmd, (list, tuple)):          # ["bash", "-lc", "the command"]
        cmd = cmd[-1] if len(cmd) >= 3 and cmd[1] in ("-lc", "-c") else " ".join(map(str, cmd))
    return None if cmd is None else str(cmd)


def tool_ops(data, text=True):
    """Operations for one tool call (PreToolUse / PostToolUse / PostToolUseFailure payload). Empty for the
    pcctl tools themselves: the daemon records those, with more detail."""
    name = str(data.get("tool_name") or "")
    ti = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    resp, cwd = data.get("tool_response"), data.get("cwd")
    low = name.lower()
    if not name or low.startswith("mcp__pc__") or low.startswith("pc."):
        return []
    if data.get("source") == "opencode":         # its names for the pcctl tools, called directly or through code
        if low.startswith("pc_") or (low == "execute" and "tools.pc." in str(ti.get("code") or "")
                                     and not re.search(r"tools\.(?!pc\.)\w", str(ti.get("code")))):
            return []
    if low in ("bash", "shell", "exec", "exec_command", "local_shell", "unified_exec") and _command(ti) is not None:
        cmd = _command(ti)
        if cmd.lstrip().startswith("*** Begin Patch") or "apply_patch" in cmd[:40] and "*** Begin Patch" in cmd:
            files = parse_patch(cmd, cwd)
            if files:
                return [{"op": "edit", "d": f} for f in files]
        d = {"chars": len(cmd)}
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
        files = parse_patch(ti.get("patch") or ti.get("input") or _command(ti) or "", cwd)
        return [{"op": "edit", "d": f} for f in files] or [{"op": "tool", "d": {"name": name}}]
    if low in ("edit", "multiedit", "write", "notebookedit"):
        path = _abs(ti.get("file_path") or ti.get("filePath") or ti.get("notebook_path") or ti.get("path"), cwd)
        _first = lambda *keys: next((ti[k] for k in keys if ti.get(k) is not None), None)      # noqa: E731
        if "old_string" not in ti and _first("oldString", "old_text", "oldText") is not None:   # other spellings
            ti = dict(ti, old_string=_first("oldString", "old_text", "oldText"),
                      new_string=_first("newString", "new_text", "newText") or "")
        if low == "write":
            created = isinstance(resp, dict) and resp.get("type") == "create"
            d = {"path": path, "kind": "create" if created else "write", "add": _lines(ti.get("content"))}
        elif low == "notebookedit":
            d = {"path": path, "kind": "notebook"}
        else:
            add, rem = _patch_delta(ti, resp)
            d = {"path": path, "kind": "edit", "add": add, "del": rem}
        return [{"op": "edit", "d": d}]
    if low == "read":
        return [{"op": "read", "d": {"path": _abs(ti.get("file_path") or ti.get("filePath") or ti.get("path"), cwd)}}]
    if low in ("grep", "glob"):
        d = {"tool": name, "pattern": clip(ti.get("pattern") or "", 200)}
        if ti.get("path"):
            d["path"] = _abs(ti["path"], cwd)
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
    if text:                                     # the most telling argument, when there is a short one
        for key in ("skill", "query", "url", "path", "file_path", "name", "description", "prompt", "command", "code"):
            if isinstance(ti.get(key), str) and ti[key].strip():
                d["arg"] = clip(redact(" ".join(ti[key].split())), 160)
                break
    return [{"op": "tool", "d": d}]


def from_hook(event, data, text=True):
    """Journal operations for one hook event: a list of {"op", "d"} with optional "err" and "ms".
    `text=False` keeps lengths and paths but not commands, prompts and messages."""
    data = data if isinstance(data, dict) else {}
    if event in ("pre-tool", "post-tool", "tool-failed"):
        ops = tool_ops(data, text)
        ms = data.get("duration_ms")
        for o in ops:
            if isinstance(ms, (int, float)) and event != "pre-tool":
                o["ms"] = int(ms)
            if event == "tool-failed":
                error = " ".join(str(data.get("error") or "failed").split())
                code = re.match(r"Exit code (\d+)", error)
                if code and o["op"] == "shell":
                    o["d"]["exit"] = int(code.group(1))
                    error = error[code.end():].strip() or f"exit code {code.group(1)}"
                if data.get("is_interrupt"):
                    o["d"]["interrupted"] = True
                o["err"] = clip(redact(error), 300) if text else "failed"
        return ops
    if event == "prompt":
        prompt = str(data.get("prompt") or "")
        d = {"chars": len(prompt)}
        auto = _AUTOMATIC.match(prompt)
        if auto:                                 # keep what it is about, not the markup around it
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


def make_entry(op, who=None, client=None, session=None, cwd=None, model=None, now=None):
    """A complete journal line for an operation produced by `from_hook`."""
    ms = op.get("ms") if isinstance(op.get("ms"), (int, float)) else None
    started = (time.time() if now is None else now) - (ms or 0) / 1000
    e = {"t": round(started, 3), "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started))}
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
