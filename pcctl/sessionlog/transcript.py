"""Convert a tool call into a session transcript and attachments."""

import base64
import json
import mimetypes
import os
import re
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from .common import TEXT_KEEP, Wire, flat, stamp


class SessionWriter(Protocol):
    """State and storage operations needed to write one transcript."""

    n: int
    dir: str
    fetch: Callable[[str], bytes] | None
    meta: Wire

    def put(self, rel: str, data: bytes) -> str:
        """Write a new attachment."""
        ...

    def md(self, text: str) -> None:
        """Append a Markdown transcript fragment."""
        ...

    def save(self) -> None:
        """Save the session metadata."""
        ...


def record(log: SessionWriter, name: object, args: Wire, result: Wire, ms: float) -> None:
    """Write the attachments, transcript and updated metadata for a completed call."""
    log.n += 1
    n = f"{log.n:04d}"
    t = time.time()
    files_in: list[str] = []
    files_out: list[str] = []
    shots: list[str] = []
    a = json.loads(json.dumps(args, default=str))
    # files that came in with the request
    if name == "files" and a.get("action") == "write":
        data = (
            base64.b64decode(a["content_base64"])
            if a.get("content_base64") is not None
            else str(a.get("content", "")).encode()
        )
        rel = log.put(f"input/{n}-{flat(a.get('path'))}", data)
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
            rel = log.put(f"input/{n}-task/{flat(item.get('name'))}", data)
            files_in.append(rel)
            a["files"][i] = {"name": item.get("name"), "saved_as": rel, "bytes": len(data)}
    # what went back
    out: list[Wire] = []
    texts: list[str] = []
    for b in result.get("content", []):
        kind = b.get("type")
        if kind == "image":
            ext = mimetypes.guess_extension(b.get("mimeType") or "image/png") or ".png"
            rel = log.put(f"screenshot/{n}-{name}{ext}", base64.b64decode(b.get("data", "")))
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
            rel = log.put(f"output/{n}-task/{fname}" if name == "task" else f"output/{n}-{fname}", data)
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
        files_out.append(log.put(f"output/{n}-{flat(a.get('path'))}", body.encode()))
    if name == "record" and a.get("action") == "stop":
        for m in re.finditer(r"-> (/\S+?\.(?:mp4|webm|mkv))", "\n".join(texts)):
            try:
                dst = str(Path(log.dir) / "video" / Path(m.group(1)).name)
                if not Path(dst).exists():
                    if log.fetch:  # made in the session's own container: fetched from there
                        Path(dst).parent.mkdir(parents=True, exist_ok=True)
                        with Path(dst + ".part").open("wb") as f:
                            f.write(log.fetch(m.group(1)))
                        Path(dst + ".part").replace(dst)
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
            log.put(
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
        head, unused_separator, body = texts[0].partition("\n")
        att = [
            f"- [{os.path.relpath(p, 'output')}]({os.path.relpath(p, 'output')}) · "
            f"{(Path(log.dir) / p).stat().st_size} bytes"
            for p in files_out
        ]
        links = [
            f"- {b['name']} ({b.get('size')} bytes, too big to carry): {b['uri']}"
            for b in result.get("content", [])
            if b.get("type") == "resource_link"
        ]
        files_out.insert(
            0,
            log.put(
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
        rec_msg = log.put(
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
        "n": log.n,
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
    with (Path(log.dir) / "log" / "transcript.jsonl").open("a", encoding="utf-8") as f:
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
    log.md("\n".join(lines))
    log.meta["last"] = t
    log.meta["last_at"] = stamp(t)
    log.meta["calls"] += 1
    log.meta["tools"][name] = log.meta["tools"].get(name, 0) + 1
    log.save()
