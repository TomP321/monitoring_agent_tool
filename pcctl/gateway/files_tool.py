"""Remote file tool dispatch."""

import base64
import mimetypes
import time
from pathlib import Path

from .. import tasks
from ..mcp.models import ToolError, Wire
from .configuration import INLINE_FILE_LIMIT
from .models import ToolSession
from .paths import resolve


def tool_files(session: ToolSession, a: Wire) -> list[Wire]:
    """Read, describe or write a file through the existing tool."""
    action, path = a.get("action"), resolve(a.get("path"), home=str(session.settings.home))
    if not a.get("path"):
        raise ToolError("files needs a path")
    if action == "list":
        try:
            names = sorted([p.name for p in Path(path).iterdir()])
        except OSError as e:
            raise ToolError(f"cannot list {path}: {e.strerror}") from None
        lines = []
        for name in names[:1000]:
            try:
                st = (Path(path) / name).stat()
            except OSError:
                lines.append(f"?           {name}")
                continue
            kind = "/" if (Path(path) / name).is_dir() else ""
            lines.append(
                f"{st.st_size:>11}  {time.strftime('%Y-%m-%d %H:%M', time.localtime(st.st_mtime))}  {name}{kind}"
            )
        more = f"\n… and {len(names) - 1000} more" if len(names) > 1000 else ""
        return [{"type": "text", "text": f"{path} ({len(names)} entries)\n" + "\n".join(lines) + more}]
    if action == "info":
        try:
            st = Path(path).stat()
        except OSError as e:
            raise ToolError(f"{path}: {e.strerror}") from None
        kind = "folder" if Path(path).is_dir() else (mimetypes.guess_type(path)[0] or "file")
        return [
            {
                "type": "text",
                "text": f"{path}\n{kind}, {st.st_size} bytes, modified "
                f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(st.st_mtime))}\n"
                f"download: GET {session.link(path)} on this server, with the same API key",
            }
        ]
    if action == "write":
        if a.get("content_base64") is not None:
            try:
                data = base64.b64decode(a["content_base64"], validate=True)
            except ValueError:
                raise ToolError("content_base64 is not valid base64") from None
        elif isinstance(a.get("content"), str):
            data = a["content"].encode()
        else:
            raise ToolError("write needs content or content_base64")
        existed = Path(path).exists()
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            with Path(path).open("ab" if a.get("append") else "wb") as f:
                f.write(data)
        except OSError as e:
            raise ToolError(f"cannot write {path}: {e.strerror}") from None
        session.report(
            "edit",
            {
                "path": path,
                "kind": "append" if a.get("append") else ("write" if existed else "create"),
                "bytes": len(data),
            },
        )
        return [{"type": "text", "text": f"Wrote {len(data)} bytes to {path}."}]
    if action == "read":
        try:
            size = Path(path).stat().st_size
            mime = mimetypes.guess_type(path)[0] or ""
            if mime in ("image/png", "image/jpeg", "image/webp", "image/gif"):
                if size > 4 * 1024 * 1024:
                    raise ToolError(
                        f"{path} is a {size} byte picture: too big to return, fetch {session.link(path)} instead"
                    )
                with Path(path).open("rb") as f:
                    data = f.read()
                session.report("read", {"path": path})
                return [
                    {"type": "text", "text": f"{path} ({mime}, {size} bytes)"},
                    {"type": "image", "data": base64.b64encode(data).decode(), "mimeType": mime},
                ]
            first = max(1, int(a.get("offset") or 1))
            count = max(1, min(int(a.get("limit") or 2000), 20000))
            lines, total, used = [], 0, 0
            with Path(path).open("rb") as f:
                if b"\0" in f.read(4096):
                    session.report("read", {"path": path})
                    blocks = tasks.file_blocks([(Path(path).name, path, size)], session.link)
                    how = (
                        "inside this result"
                        if blocks and blocks[0]["type"] == "resource"
                        else f"too big to return here: download {session.link(path)} with the same API key"
                    )
                    return [{"type": "text", "text": f"{path} ({mime or 'binary'}, {size} bytes), {how}"}, *blocks]
                f.seek(0)
                for raw in f:
                    total += 1
                    if total < first or len(lines) >= count or used > INLINE_FILE_LIMIT:
                        continue
                    lines.append(raw.decode("utf-8", "replace").rstrip("\n"))
                    used += len(raw)
        except OSError as e:
            raise ToolError(f"cannot read {path}: {e.strerror}") from None
        session.report("read", {"path": path})
        last = first + len(lines) - 1
        note = "" if (first == 1 and last >= total) else f" (lines {first}-{last} of {total})"
        return [{"type": "text", "text": f"{path}{note}\n" + "\n".join(lines)}]
    raise ToolError("action must be read, write, list or info")
