"""Tasks for the agents that live on a remote machine (sandbox/): a message and files in, a message and files out.

A remote client hands a task to Claude Code or Codex on the machine with the `task` tool of the HTTP gateway.
Each task has a folder, ~/work/tasks/<id>/:

    in/          the files sent with the messages
    out/         what the agent leaves there is returned with its answer
    task.json    agent, model, session of the agent, one entry per message (turn)
    turn-N.*     the prompt, the agent's raw output, its exit code

The agent runs detached (it survives the gateway restarting) in the desktop session, on the account the
machine was given. A later message in the same task continues the same agent session (`reply`).
"""

import base64
import json
import mimetypes
import os
import re
import secrets
import shlex
import subprocess
import time
import uuid

HOME = os.path.expanduser("~")
ROOT = os.path.join(HOME, "work", "tasks")
INLINE_FILE = 8 * 1024 * 1024        # a file larger than this comes back as a link, not inside the answer
INLINE_TOTAL = 24 * 1024 * 1024      # nor once the answer already carries this much
TEXT_TYPES = ("application/json", "application/xml", "application/x-yaml", "application/javascript",
              "application/x-sh", "application/sql", "image/svg+xml")
TEXT_EXT = (".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".yaml", ".yml", ".py", ".js", ".ts", ".sh",
            ".scad", ".html", ".css", ".log", ".ini", ".toml", ".svg", ".obj", ".gcode")
ID_RE = re.compile(r"^t-[0-9]{8}-[0-9]{6}-[0-9a-f]{4}$")

PREAMBLE = """\
[Task {id}, sent to this machine by a remote client{who}.]
Your working folder is {dir}. Files sent with this message are in {dir}/in/{inputs}.
Put every file you produce for the requester in {dir}/out/ (keep its name meaningful): the files there are
returned to them with your answer. Check your result before you finish. Your final message is what the
requester reads: say what you did, what is in out/, and anything that did not work.

Message:
"""


class TaskError(Exception):
    pass


def safe_name(name):
    """A file name sent by a client, kept inside in/: sub-folders allowed, nothing that climbs out."""
    parts = [p for p in str(name or "").replace("\\", "/").split("/") if p not in ("", ".", "..")]
    if not parts:
        raise TaskError("a file needs a name")
    return os.path.join(*parts)


def task_dir(tid):
    if not ID_RE.match(str(tid or "")):
        raise TaskError(f"no such task: {tid!r} (ids look like t-20261130-153000-ab12)")
    d = os.path.join(ROOT, tid)
    if not os.path.isfile(os.path.join(d, "task.json")):
        raise TaskError(f"no such task: {tid}")
    return d


def load(d):
    with open(os.path.join(d, "task.json"), encoding="utf-8") as f:
        return json.load(f)


def save(d, meta):
    tmp = os.path.join(d, "task.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1, ensure_ascii=False)
    os.replace(tmp, os.path.join(d, "task.json"))


def store_files(d, files):
    """Write the files of a message into in/; returns their names."""
    names = []
    for item in files or []:
        if not isinstance(item, dict):
            raise TaskError("each file is {name, content} or {name, content_base64}")
        rel = safe_name(item.get("name"))
        if item.get("content_base64") is not None:
            try:
                data = base64.b64decode(item["content_base64"], validate=True)
            except ValueError:
                raise TaskError(f"{rel}: content_base64 is not valid base64") from None
        elif isinstance(item.get("content"), str):
            data = item["content"].encode()
        else:
            raise TaskError(f"{rel}: give content or content_base64")
        path = os.path.join(d, "in", rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        names.append(rel)
    return names


def command(meta, n, d):
    """The shell command of turn n: the agent reads the prompt from a file, its output goes next to it."""
    p = lambda name: shlex.quote(os.path.join(d, f"turn-{n}.{name}"))
    model = ["--model", meta["model"]] if meta.get("model") else []
    if meta["agent"] == "claude":
        sess = ["--session-id", meta["session"]] if n == 1 else ["--resume", meta["session"]]
        argv = ["claude", "-p", "--output-format", "json", *sess, *model]
    else:
        model = ["-m", meta["model"]] if meta.get("model") else []
        if n == 1:
            argv = ["codex", "exec", "--skip-git-repo-check", "--json", "-o", os.path.join(d, f"turn-{n}.msg"), *model, "-"]
        else:
            argv = ["codex", "exec", "resume", "--skip-git-repo-check", "--json", "-o",
                    os.path.join(d, f"turn-{n}.msg"), *model, meta["session"], "-"]
    run = " ".join(shlex.quote(a) for a in argv)
    return (f"cd {shlex.quote(d)} && {run} < {p('prompt')} > {p('out')} 2> {p('err')}; "
            f"echo $? > {p('exit')}.tmp && mv {p('exit')}.tmp {p('exit')}")


def start_turn(d, meta, n, message, inputs, env, who=""):
    listing = "" if not inputs else ":\n  " + "\n  ".join(inputs)
    prompt = PREAMBLE.format(id=meta["id"], who=f" ({who})" if who else "", dir=d,
                             inputs=listing if inputs else " (none with this message)") + message
    with open(os.path.join(d, f"turn-{n}.prompt"), "w", encoding="utf-8") as f:
        f.write(prompt)
    proc = subprocess.Popen(["bash", "-c", command(meta, n, d)], cwd=d, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, env=env)
    meta["turns"].append({"n": n, "message": message[:2000], "files_in": inputs, "started": time.time(), "pid": proc.pid})
    save(d, meta)
    return proc


def create(agent, message, files, model, env, who=""):
    if agent not in ("claude", "codex"):
        raise TaskError("agent must be claude or codex")
    if not isinstance(message, str) or not message.strip():
        raise TaskError("a task needs a message")
    tid = time.strftime("t-%Y%m%d-%H%M%S-") + secrets.token_hex(2)
    d = os.path.join(ROOT, tid)
    os.makedirs(os.path.join(d, "in"))
    os.makedirs(os.path.join(d, "out"))
    meta = {"id": tid, "agent": agent, "model": model or None, "created": time.time(),
            "session": str(uuid.uuid4()) if agent == "claude" else None, "turns": []}
    inputs = store_files(d, files)
    proc = start_turn(d, meta, 1, message, inputs, env, who)
    return d, meta, proc


def reply(tid, message, files, env, who=""):
    d = task_dir(tid)
    meta = load(d)
    st = state(d, meta)
    if st["running"]:
        raise TaskError(f"{tid} is still working on message {st['turn']}: wait for it (action=result)")
    if not isinstance(message, str) or not message.strip():
        raise TaskError("reply needs a message")
    if not meta.get("session"):
        raise TaskError(f"{tid}: the agent's session is not known, it cannot be continued; start a new task")
    inputs = store_files(d, files)
    n = len(meta["turns"]) + 1
    proc = start_turn(d, meta, n, message, inputs, env, who)
    return d, meta, proc


def turn_result(d, meta, n):
    """What the agent answered in turn n: (done, exit code, message, extra info)."""
    p = lambda name: os.path.join(d, f"turn-{n}.{name}")
    try:
        with open(p("exit"), encoding="utf-8") as f:
            code = int(f.read().strip() or -1)
    except (OSError, ValueError):
        return False, None, None, {}
    info = {}
    msg = ""
    try:
        with open(p("out"), encoding="utf-8", errors="replace") as f:
            out = f.read()
    except OSError:
        out = ""
    if meta["agent"] == "claude":
        try:
            doc = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
        except (ValueError, IndexError):
            doc = {}
        msg = doc.get("result") or ""
        if doc.get("session_id") and doc["session_id"] != meta.get("session"):
            meta["session"] = doc["session_id"]
            save(d, meta)
        for k in ("total_cost_usd", "num_turns", "duration_ms", "is_error", "subtype"):
            if k in doc:
                info[k] = doc[k]
        if isinstance(doc.get("usage"), dict):
            u = doc["usage"]
            info["tokens"] = {k: u.get(k) for k in ("input_tokens", "cache_read_input_tokens",
                                                     "cache_creation_input_tokens", "output_tokens")}
    else:
        try:
            with open(p("msg"), encoding="utf-8", errors="replace") as f:
                msg = f.read().strip()
        except OSError:
            pass
        for line in out.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "thread.started" and ev.get("thread_id") and not meta.get("session"):
                meta["session"] = ev["thread_id"]
                save(d, meta)
            if ev.get("type") == "turn.completed" and isinstance(ev.get("usage"), dict):
                info["tokens"] = ev["usage"]
    if not msg:
        try:
            with open(p("err"), encoding="utf-8", errors="replace") as f:
                err = f.read().strip()
        except OSError:
            err = ""
        msg = f"(the agent gave no answer; exit code {code})" + (f"\n{err[-3000:]}" if err else "")
    return True, code, msg, info


def state(d, meta):
    n = len(meta["turns"])
    if not n:
        return {"turn": 0, "running": False}
    done, code, _msg, _info = turn_result(d, meta, n)
    if not done:
        pid = meta["turns"][-1].get("pid")
        alive = False
        if pid:
            try:
                os.kill(pid, 0)
                alive = True
            except OSError:
                alive = False
        if not alive:                         # killed, or the machine restarted under it
            return {"turn": n, "running": False, "lost": True}
    return {"turn": n, "running": not done, "exit": code}


def out_files(d):
    out = os.path.join(d, "out")
    found = []
    for folder, _dirs, names in os.walk(out):
        for name in sorted(names):
            path = os.path.join(folder, name)
            try:
                found.append((os.path.relpath(path, out), path, os.path.getsize(path)))
            except OSError:
                pass
    return sorted(found)


def is_text(path, mime):
    return mime.startswith("text/") or mime in TEXT_TYPES or path.lower().endswith(TEXT_EXT)


def file_blocks(files, link, inline=True):
    """MCP content for files: inside the answer when small enough (pictures also as images, so the model sees
    them), otherwise a link to download them with the same API key."""
    blocks, used = [], 0
    for rel, path, size in files:
        mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
        uri = link(path)
        if inline and size <= INLINE_FILE and used + size <= INLINE_TOTAL:
            with open(path, "rb") as f:
                data = f.read()
            used += size
            if mime in ("image/png", "image/jpeg", "image/webp", "image/gif"):
                blocks.append({"type": "image", "data": base64.b64encode(data).decode(), "mimeType": mime})
            if is_text(path, mime):
                try:
                    blocks.append({"type": "resource", "resource": {"uri": uri, "mimeType": mime,
                                                                    "text": data.decode("utf-8")}})
                    continue
                except UnicodeDecodeError:
                    pass
            blocks.append({"type": "resource", "resource": {"uri": uri, "mimeType": mime,
                                                            "blob": base64.b64encode(data).decode()}})
        else:
            blocks.append({"type": "resource_link", "uri": uri, "name": rel, "mimeType": mime, "size": size})
    return blocks


def human(n):
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024


def summary(d, meta):
    st = state(d, meta)
    t = meta["turns"][-1] if meta["turns"] else {}
    age = time.time() - t.get("started", time.time())
    status = ("working" if st["running"] else "lost (the agent stopped without answering)" if st.get("lost")
              else "done" if st.get("exit") == 0 else f"ended with exit code {st.get('exit')}")
    return (f"{meta['id']}  {meta['agent']}{'/' + meta['model'] if meta.get('model') else ''}  "
            f"message {st['turn']}: {status}, {age:.0f} s ago  — {t.get('message', '')[:80]!r}")


def listing(limit=30):
    try:
        ids = sorted((n for n in os.listdir(ROOT) if ID_RE.match(n)), reverse=True)[:limit]
    except OSError:
        ids = []
    lines = []
    for tid in ids:
        d = os.path.join(ROOT, tid)
        try:
            lines.append(summary(d, load(d)))
        except (OSError, ValueError, KeyError):
            continue
    return "\n".join(lines) or "No tasks yet."
