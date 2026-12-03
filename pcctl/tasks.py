"""Tasks for the agents that live on a remote machine (sandbox/): a message and files in, a message and files out.

A remote client hands a task to Claude Code or Codex on the machine with the `task` tool of the HTTP gateway.
Each task has a folder, ~/work/tasks/<id>/:

    in/          the files sent with the messages
    out/         what the agent leaves there is returned with its answer
    task.json    agent, model, session of the agent, one entry per message (turn)
    turn-N.*     the prompt, the agent's raw output, its exit code

The agent runs detached (it survives the gateway restarting) in the desktop session, on the account the
machine was given. A later message in the same task continues the same agent session (`reply`).

On a sandbox with a launcher (PCCTL_TASK_LAUNCHER=http://launcher:8767, its token in the file named by
PCCTL_TASK_LAUNCHER_TOKEN_FILE) the agent does not run here: every task gets a container of its own (see
sandbox/image/bin/sandbox-launcher), which sees only its task folder, and `pcctl task-run` runs the turn there.
"""

import base64
import json
import urllib.error
import urllib.request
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
INLINE_FILE = 8 * 1024 * 1024  # a file larger than this comes back as a link, not inside the answer
INLINE_TOTAL = 24 * 1024 * 1024  # nor once the answer already carries this much
TEXT_TYPES = (
    "application/json",
    "application/xml",
    "application/x-yaml",
    "application/javascript",
    "application/x-sh",
    "application/sql",
    "image/svg+xml",
)
TEXT_EXT = (
    ".txt",
    ".md",
    ".csv",
    ".tsv",
    ".json",
    ".xml",
    ".yaml",
    ".yml",
    ".py",
    ".js",
    ".ts",
    ".sh",
    ".scad",
    ".html",
    ".css",
    ".log",
    ".ini",
    ".toml",
    ".svg",
    ".obj",
    ".gcode",
)
ID_RE = re.compile(r"^t-[0-9]{8}-[0-9]{6}-[0-9a-f]{4}$")
LAUNCHER = os.environ.get("PCCTL_TASK_LAUNCHER") or ""
LAUNCHER_TOKEN_FILE = os.environ.get("PCCTL_TASK_LAUNCHER_TOKEN_FILE") or ""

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
        # stream-json: besides the answer it carries Claude's rate_limit_event (5-hour and weekly windows)
        argv = ["claude", "-p", "--output-format", "stream-json", "--verbose", *sess, *model]
    else:
        model = ["-m", meta["model"]] if meta.get("model") else []
        if n == 1:
            argv = [
                "codex",
                "exec",
                "--skip-git-repo-check",
                "--json",
                "-o",
                os.path.join(d, f"turn-{n}.msg"),
                *model,
                "-",
            ]
        else:
            argv = [
                "codex",
                "exec",
                "resume",
                "--skip-git-repo-check",
                "--json",
                "-o",
                os.path.join(d, f"turn-{n}.msg"),
                *model,
                meta["session"],
                "-",
            ]
    run = " ".join(shlex.quote(a) for a in argv)
    return (
        f"cd {shlex.quote(d)} && {run} < {p('prompt')} > {p('out')} 2> {p('err')}; "
        f"echo $? > {p('exit')}.tmp && mv {p('exit')}.tmp {p('exit')}"
    )


def start_turn(d, meta, n, message, inputs, env, who=""):
    listing = "" if not inputs else ":\n  " + "\n  ".join(inputs)
    prompt = (
        PREAMBLE.format(
            id=meta["id"],
            who=f" ({who})" if who else "",
            dir=d,
            inputs=listing if inputs else " (none with this message)",
        )
        + message
    )
    with open(os.path.join(d, f"turn-{n}.prompt"), "w", encoding="utf-8") as f:
        f.write(prompt)
    if LAUNCHER:  # a container of its own runs it (pcctl task-run, over there)
        answer = launcher("POST", "/turn", {"task": meta["id"], "turn": n})
        meta["turns"].append(
            {
                "n": n,
                "message": message[:2000],
                "files_in": inputs,
                "started": time.time(),
                "worker": answer.get("container"),
                "exec": answer.get("exec"),
            }
        )
        save(d, meta)
        return None
    proc = subprocess.Popen(
        ["bash", "-c", command(meta, n, d)],
        cwd=d,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=env,
    )
    meta["turns"].append(
        {"n": n, "message": message[:2000], "files_in": inputs, "started": time.time(), "pid": proc.pid}
    )
    save(d, meta)
    from . import taskview

    taskview.open_window(d, n, env)  # the work in a window of the desktop, for the screen recording
    return proc


def launcher(method, path, body=None, timeout=240):
    """A call to the sandbox's launcher; TaskError with its reason when it refuses or cannot be reached."""
    try:
        with open(LAUNCHER_TOKEN_FILE, encoding="utf-8") as f:
            token = f.read().strip()
    except OSError as e:
        raise TaskError(f"the launcher's token cannot be read ({LAUNCHER_TOKEN_FILE}: {e.strerror})") from None
    req = urllib.request.Request(
        LAUNCHER.rstrip("/") + path,
        json.dumps(body).encode() if body is not None else None,
        {"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            why = json.loads(e.read()).get("error")
        except ValueError:
            why = e.reason
        raise TaskError(f"the task's container could not be started: {why}") from None
    except (OSError, ValueError) as e:
        raise TaskError(f"the launcher does not answer ({e})") from None


def run_turn(d, n):
    """`pcctl task-run DIR N`, inside a task's own container: the turn in the foreground, shown in a window."""
    try:  # nobody reads this process's output: what goes wrong before the
        fd = os.open(os.path.join(d, f"turn-{n}.start.err"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        os.dup2(fd, 2)  # agent starts is kept next to the turn, and ends it with a code
    except OSError:
        pass
    try:
        meta = load(d)
        from . import taskview

        taskview.open_window(d, n, dict(os.environ))
        return subprocess.run(["bash", "-c", command(meta, n, d)], cwd=d, stdin=subprocess.DEVNULL).returncode
    except Exception:
        import traceback

        traceback.print_exc()
        exit_file = os.path.join(d, f"turn-{n}.exit")
        if not os.path.exists(exit_file):
            with open(exit_file, "w", encoding="utf-8") as f:
                f.write("70\n")
        return 70


def create(agent, message, files, model, env, who=""):
    if agent not in ("claude", "codex"):
        raise TaskError("agent must be claude or codex")
    if not isinstance(message, str) or not message.strip():
        raise TaskError("a task needs a message")
    tid = time.strftime("t-%Y%m%d-%H%M%S-") + secrets.token_hex(2)
    d = os.path.join(ROOT, tid)
    os.makedirs(os.path.join(d, "in"))
    os.makedirs(os.path.join(d, "out"))
    meta = {
        "id": tid,
        "agent": agent,
        "model": model or None,
        "created": time.time(),
        "session": str(uuid.uuid4()) if agent == "claude" else None,
        "turns": [],
    }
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
        doc, readings = {}, []
        for line in out.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            if ev.get("type") == "result" or "result" in ev and "session_id" in ev:
                doc = ev
            elif ev.get("type") == "rate_limit_event":
                w = (ev.get("rate_limit_info") or {}).get("unifiedWindows")
                if w:
                    readings.append(w)
        if readings:
            info["limits"] = readings[-1]
            # the first reading stands for the start of the turn, the last for its end: what the turn took
            started = meta["turns"][n - 1].get("started") if len(meta["turns"]) >= n else None
            record_limits(p("limits"), "claude", readings[0], readings[-1], started, meta.get("id"))
        msg = doc.get("result") or ""
        if doc.get("session_id") and doc["session_id"] != meta.get("session"):
            meta["session"] = doc["session_id"]
            save(d, meta)
        for k in ("total_cost_usd", "num_turns", "duration_ms", "is_error", "subtype"):
            if k in doc:
                info[k] = doc[k]
        if isinstance(doc.get("usage"), dict):
            u = doc["usage"]
            info["tokens"] = {
                k: u.get(k)
                for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")
            }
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


LIMITS = os.path.join(HOME, ".local", "state", "sandbox", "limits.jsonl")


def limit_record(t, agent, windows, source, task=None):
    rec = {"t": round(t, 3), "agent": agent, "source": source}
    if task:
        rec["task"] = task
    for name, minutes in (("five_hour", 300), ("seven_day", 10080)):
        w = windows.get(name) if isinstance(windows, dict) else None
        if isinstance(w, dict) and w.get("utilization") is not None:
            u = float(w["utilization"])
            rec[name] = {
                "used_pct": round(u * 100 if u <= 1.0 else u, 1),
                "resets_at": w.get("resetsAt"),
                "window_min": minutes,
            }
    return rec


def record_limits(marker, agent, first, last, started=None, task=None):
    """Write down the subscription limits a turn reported: the first reading at the turn's start, the last at
    its end (once per turn; the monitor copies the file and works out what each session took)."""
    if os.path.exists(marker):
        return
    recs = [limit_record(started, agent, first, "task-start", task)] if started else []
    recs.append(limit_record(time.time(), agent, last, "task-end", task))
    try:
        os.makedirs(os.path.dirname(LIMITS), exist_ok=True)
        with open(LIMITS, "a", encoding="utf-8") as f:
            f.write("".join(json.dumps(r) + "\n" for r in recs))
        open(marker, "w").close()
    except OSError:
        pass


def state(d, meta):
    n = len(meta["turns"])
    if not n:
        return {"turn": 0, "running": False}
    done, code, _msg, _info = turn_result(d, meta, n)
    if not done and meta["turns"][-1].get("exec"):  # in a container of its own: ask the launcher
        try:
            turn = launcher("GET", f"/task/{meta['id']}", timeout=20).get("turn") or {}
        except TaskError:
            return {"turn": n, "running": True}  # cannot tell: it is not declared lost for that
        if turn.get("exec") == meta["turns"][-1]["exec"] and not turn.get("running"):
            done, code, _msg, _info = turn_result(d, meta, n)  # it may have ended in between
            if not done:
                return {"turn": n, "running": False, "lost": True}
        return {"turn": n, "running": not done, "exit": code}
    if not done:
        pid = meta["turns"][-1].get("pid")
        alive = False
        if pid:
            try:
                os.kill(pid, 0)
                alive = True
            except OSError:
                alive = False
        if not alive:  # killed, or the machine restarted under it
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
                    blocks.append(
                        {"type": "resource", "resource": {"uri": uri, "mimeType": mime, "text": data.decode("utf-8")}}
                    )
                    continue
                except UnicodeDecodeError:
                    pass
            blocks.append(
                {
                    "type": "resource",
                    "resource": {"uri": uri, "mimeType": mime, "blob": base64.b64encode(data).decode()},
                }
            )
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
    status = (
        "working"
        if st["running"]
        else "lost (the agent stopped without answering)"
        if st.get("lost")
        else "done"
        if st.get("exit") == 0
        else f"ended with exit code {st.get('exit')}"
    )
    return (
        f"{meta['id']}  {meta['agent']}{'/' + meta['model'] if meta.get('model') else ''}  "
        f"message {st['turn']}: {status}, {age:.0f} s ago  — {t.get('message', '')[:80]!r}"
    )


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
