"""The record of one MCP session of a remote client: what it asked, what it got back, the files that went
each way. One folder per session, named after the session's UUID (uuid4):

    session.json        client, API key name, address, start, last activity, end, number of calls, calls in
                        progress (busy)
    screenshot/         every picture returned to the client (NNNN-tool.png)
    video/              videos the client made with `record` (the monitor adds screen.mp4)
    input/              what the client sent: NNNN-task.md (the message to an agent, with links to its
                        attachments) and the files themselves (NNNN-task/..., files write)
    output/             what went back: NNNN-task.md (an agent's answer, with links to its files), the files
                        themselves (NNNN-task/...), and the files of files read
    log/                transcript.jsonl: one line per tool call, arguments and result (files by reference)
                        (the monitor adds journal.log, exec.log, usage.txt)
    messages/           transcript.md: the conversation to read, pictures inline; NNNN-task-<id>.md: each
                        answer of an agent of the machine

The folder lives in the machine's state directory (PCCTL_SESSIONS_DIR); on a sandbox the monitor container
copies it out of the agents' reach and adds the screen video of the session, its journal, the programs started
and the resources used (see sandbox/image/bin/sandbox-monitor).
"""

import base64
import json
import mimetypes
import os
import re
import shutil
import threading
import time
import uuid

from . import config

ROOT = os.environ.get("PCCTL_SESSIONS_DIR") or os.path.join(config.STATE_DIR, "sessions")
TEXT_KEEP = 200_000  # characters of one text block kept in the transcript
HOME = os.path.expanduser("~")


def stamp(t=None):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t if t is not None else time.time()))


def flat(path):
    """A file name for a path of the machine, inside the session folder (no sub-folders to climb out of)."""
    path = str(path or "file")
    if path.startswith(HOME + "/"):
        path = path[len(HOME) + 1 :]
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", path.strip("/")) or "file"
    return name[-120:]


class SessionLog:
    def __init__(self, sid=None, key_name=None, peer=None, root=None):
        self.id = sid if sid and re.fullmatch(r"[0-9a-f-]{36}", sid) else str(uuid.uuid4())
        self.dir = os.path.join(root or ROOT, self.id)
        self.lock = threading.Lock()
        self.n = 0
        self.fetch = None  # path -> bytes, for a file made in the session's own container
        self.meta = {
            "id": self.id,
            "key": key_name,
            "peer": peer,
            "client": None,
            "started": time.time(),
            "started_at": stamp(),
            "last": time.time(),
            "ended": None,
            "calls": 0,
            "tools": {},
            "busy": 0,
            "busy_since": None,
        }
        self.ok = True
        try:
            for sub in ("screenshot", "video", "input", "output", "log", "messages"):
                os.makedirs(os.path.join(self.dir, sub), exist_ok=True)
            self.save()
            self.md(f"# Session {self.id}\n\nStarted {self.meta['started_at']} · API key `{key_name}` · from {peer}\n")
        except OSError:
            self.ok = False  # never let the record stop the work

    # -------------------------------------------------------------- writing
    def save(self):
        tmp = os.path.join(self.dir, "session.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.meta, f, indent=1, ensure_ascii=False)
        os.replace(tmp, os.path.join(self.dir, "session.json"))

    def md(self, text):
        with open(os.path.join(self.dir, "messages", "transcript.md"), "a", encoding="utf-8") as f:
            f.write(text + "\n")

    def put(self, rel, data):
        path = os.path.join(self.dir, rel)
        base, ext = os.path.splitext(path)
        k = 1
        while os.path.exists(path):  # never overwrite: a file sent twice is kept twice
            k += 1
            path = f"{base}-{k}{ext}"
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return os.path.relpath(path, self.dir)

    def client(self, info):
        if not self.ok:
            return
        with self.lock:
            self.meta["client"] = {"name": info.get("name"), "version": info.get("version")}
            self.save()
            self.md(f"Client: **{info.get('name') or '?'}** {info.get('version') or ''}\n")

    def end(self):
        if not self.ok:
            return
        with self.lock:
            self.meta["ended"] = time.time()
            self.meta["ended_at"] = stamp()
            self.save()
            self.md(f"\n---\nSession closed by the client at {self.meta['ended_at']}.")

    # -------------------------------------------------------------- one call
    def begin(self, name):
        """A call has started: a long one (a task waits up to 25 minutes) is written down only when it ends, so
        whoever reads the folder (the monitor) must know the session is not idle meanwhile."""
        if not self.ok:
            return
        try:
            with self.lock:
                self.meta["busy"] = self.meta.get("busy", 0) + 1
                if self.meta["busy"] == 1:
                    self.meta["busy_since"] = time.time()
                self.meta["busy_tool"] = name
                self.save()
        except Exception:
            pass

    def finish(self):
        """A call has ended (also when it failed before being recorded)."""
        if not self.ok:
            return
        try:
            with self.lock:
                self._finish()
                self.save()
        except Exception:
            pass

    def _finish(self):
        self.meta["busy"] = max(self.meta.get("busy", 0) - 1, 0)
        if not self.meta["busy"]:
            self.meta["busy_since"] = None
            self.meta.pop("busy_tool", None)

    def call(self, name, args, result, ms):
        if not self.ok:
            return
        try:
            with self.lock:
                if self.meta.get("busy"):
                    self._finish()
                self._call(name, args if isinstance(args, dict) else {}, result, ms)
        except Exception:  # the record is best effort; the client gets its answer anyway
            pass

    def _call(self, name, args, result, ms):
        self.n += 1
        n = f"{self.n:04d}"
        t = time.time()
        files_in, files_out, shots = [], [], []
        a = json.loads(json.dumps(args, default=str))
        # files that came in with the request
        if name == "files" and a.get("action") == "write":
            data = (
                base64.b64decode(a["content_base64"])
                if a.get("content_base64") is not None
                else str(a.get("content", "")).encode()
            )
            rel = self.put(f"input/{n}-{flat(a.get('path'))}", data)
            files_in.append(rel)
            for k in ("content", "content_base64"):
                if k in a:
                    a[k] = f"<{len(data)} bytes, saved as {rel}>"
        if name == "task" and isinstance(a.get("files"), list):
            for i, item in enumerate(a["files"]):
                if not isinstance(item, dict):
                    continue
                data = (
                    base64.b64decode(item["content_base64"])
                    if item.get("content_base64") is not None
                    else str(item.get("content", "")).encode()
                )
                rel = self.put(f"input/{n}-task/{flat(item.get('name'))}", data)
                files_in.append(rel)
                a["files"][i] = {"name": item.get("name"), "saved_as": rel, "bytes": len(data)}
        # what went back
        out = []
        texts = []
        for b in result.get("content", []):
            kind = b.get("type")
            if kind == "image":
                ext = mimetypes.guess_extension(b.get("mimeType") or "image/png") or ".png"
                rel = self.put(f"screenshot/{n}-{name}{ext}", base64.b64decode(b.get("data", "")))
                shots.append(rel)
                out.append({"type": "image", "saved_as": rel})
            elif kind == "resource":
                r = b.get("resource") or {}
                data = base64.b64decode(r["blob"]) if "blob" in r else str(r.get("text", "")).encode()
                uri = str(r.get("uri", "file"))
                fname = flat(uri.rsplit("/", 1)[-1])
                if name == "task" and "/out/" in uri:  # a task's file keeps its sub-folders of out/
                    from urllib.parse import unquote

                    parts = [flat(p) for p in unquote(uri.split("/out/", 1)[1]).split("/") if p not in ("", ".", "..")]
                    fname = "/".join(parts) or fname
                rel = self.put(f"output/{n}-task/{fname}" if name == "task" else f"output/{n}-{fname}", data)
                files_out.append(rel)
                out.append({"type": "resource", "uri": r.get("uri"), "saved_as": rel, "bytes": len(data)})
            elif kind == "resource_link":
                out.append({k: b.get(k) for k in ("type", "uri", "name", "size")})
            else:
                text = str(b.get("text", ""))
                texts.append(text)
                out.append({"type": kind, "text": text[:TEXT_KEEP]})
        if (
            name == "files"
            and a.get("action") == "read"
            and not result.get("isError")
            and texts
            and not files_out
            and not shots
        ):
            body = texts[0].split("\n", 1)[1] if "\n" in texts[0] else ""
            files_out.append(self.put(f"output/{n}-{flat(a.get('path'))}", body.encode()))
        if name == "record" and a.get("action") == "stop":
            for m in re.finditer(r"-> (/\S+?\.(?:mp4|webm|mkv))", "\n".join(texts)):
                try:
                    dst = os.path.join(self.dir, "video", os.path.basename(m.group(1)))
                    if not os.path.exists(dst):
                        if self.fetch:  # made in the session's own container: fetched from there
                            os.makedirs(os.path.dirname(dst), exist_ok=True)
                            with open(dst + ".part", "wb") as f:
                                f.write(self.fetch(m.group(1)))
                            os.replace(dst + ".part", dst)
                        else:
                            shutil.copyfile(m.group(1), dst)
                except Exception:
                    pass
        if name == "task" and a.get("message"):  # the request itself, as markdown, beside its files
            tid = texts[0].split()[1] if texts and texts[0].startswith("Task t-") else a.get("id")
            att = [
                f"- [{x['name']}]({os.path.relpath(x['saved_as'], 'input')}) · {x['bytes']} bytes"
                for x in a.get("files", [])
                if isinstance(x, dict) and x.get("saved_as")
            ]
            files_in.insert(
                0,
                self.put(
                    f"input/{n}-task.md",
                    "\n".join(
                        [
                            f"# Request {n} · {stamp(t)} · task {a.get('action')}",
                            "",
                            f"- agent: {a.get('agent') or 'claude'}"
                            + (f" · model: {a['model']}" if a.get("model") else ""),
                            f"- task: {tid or '?'}",
                            "",
                            "## Message",
                            "",
                            str(args.get("message")).strip(),
                            "",
                            "## Attached files",
                            "",
                            *(att or ["(none)"]),
                            "",
                        ]
                    ).encode(),
                ),
            )
        if name == "task" and texts and texts[0].startswith("Task t-"):  # the answer, as markdown, beside its files
            head, _, body = texts[0].partition("\n")
            att = [
                f"- [{os.path.relpath(p, 'output')}]({os.path.relpath(p, 'output')}) · "
                f"{os.path.getsize(os.path.join(self.dir, p))} bytes"
                for p in files_out
            ]
            links = [
                f"- {b['name']} ({b.get('size')} bytes, too big to carry): {b['uri']}"
                for b in result.get("content", [])
                if b.get("type") == "resource_link"
            ]
            files_out.insert(
                0,
                self.put(
                    f"output/{n}-task.md",
                    "\n".join(
                        [
                            f"# Answer {n} · {stamp(t)}",
                            "",
                            f"{head}",
                            "",
                            "## Answer",
                            "",
                            body.strip(),
                            "",
                            "## Attached files",
                            "",
                            *(att + links or ["(none)"]),
                            "",
                        ]
                    ).encode(),
                ),
            )
        if name == "task" and texts and texts[0].startswith("Task t-"):  # an agent's answer: its own file
            tid = texts[0].split()[1]
            rec_msg = self.put(
                f"messages/{n}-task-{tid}.md",
                (
                    f"# {texts[0].splitlines()[0]}\n\n"
                    f"Request:\n\n{args.get('message') or '(result of an earlier message)'}\n\n"
                    f"Answer:\n\n" + "\n".join(texts[0].splitlines()[1:]).strip() + "\n"
                ).encode(),
            )
        else:
            rec_msg = None
        rec = {
            "n": self.n,
            "t": round(t, 3),
            "time": stamp(t),
            "tool": name,
            "args": a,
            "result": out,
            "error": bool(result.get("isError")),
            "ms": int(ms),
            "files_in": files_in,
            "files_out": files_out,
            "screenshots": shots,
            "message": rec_msg,
        }
        with open(os.path.join(self.dir, "log", "transcript.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        # readable form
        shown = json.dumps(a, ensure_ascii=False, indent=1)
        lines = [
            f"\n## {n} · {stamp(t)} · `{name}` · {ms / 1000:.1f} s" + (" · **error**" if rec["error"] else ""),
            "",
            "Request:",
            "```json",
            shown[:20000],
            "```",
            "",
            "Answer:",
        ]
        for text in texts:
            lines += ["```", text[:20000], "```"]
        lines += [f"![{p}](../{p})" for p in shots]  # transcript.md is in messages/
        lines += [f"- file sent: [{p}](../{p})" for p in files_in]
        lines += [f"- file returned: [{p}](../{p})" for p in files_out]
        self.md("\n".join(lines))
        self.meta["last"] = t
        self.meta["last_at"] = stamp(t)
        self.meta["calls"] += 1
        self.meta["tools"][name] = self.meta["tools"].get(name, 0) + 1
        self.save()
