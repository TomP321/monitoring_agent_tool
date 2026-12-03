from __future__ import annotations

import json
import time
from typing import Any, cast

from ..common import out
from .remote import Remote


def recording(remote: Remote) -> dict[str, Any]:
    """The recording part of the monitor's status.

    Args:
        remote: the sandbox being tested.

    Returns:
        The "recording" object of /monitor/status, empty when it cannot be read.
    """
    code, body = remote.get("/monitor/status")
    try:
        return cast(dict[str, Any], json.loads(body).get("recording") or {}) if code == 200 else {}
    except (ValueError, AttributeError):
        return {}


def preflight(remote: Remote) -> tuple[bool | None, int]:
    """What must work before any agent is asked anything. Returns (desktop?, failures); prints as it goes."""
    failures = 0

    def check(good: bool, text: str, hint: str = "") -> bool:
        nonlocal failures
        failures += 0 if good else 1
        out(("  ok    " if good else "  FAIL  ") + text + ("" if good or not hint else f"\n        {hint}"))
        return good

    for _ in range(20):  # a proxy just started makes its certificate first
        code, body = remote.get("/healthz", key=False, timeout=15)
        if code == 200:
            break
        time.sleep(3)
    if not check(
        code == 200, f"{remote.base} answers", f"got: {body[:200] or code}. Is it started? `sandboxctl start DIR`"
    ):
        return None, failures
    check(remote.get("/monitor/status", key=False)[0] == 401, "without the API key the door is closed (401)")
    code, body = remote.get("/monitor/status")
    if not check(code == 200, "the API key opens it", f"HTTP {code}: wrong key? see `sandboxctl key DIR list --show`"):
        return None, failures
    try:
        status = json.loads(body)
    except ValueError:
        status = {}
    desktop, s = None, remote.session()
    try:
        info = s.start()
        tools = [t["name"] for t in cast(dict[str, Any], s.post("tools/list"))["tools"]]
        desktop = "screenshot" in tools
        check(
            {"shell", "files", "task"} <= set(tools),
            f"MCP: server {info['serverInfo'].get('title') or info['serverInfo']['name']} "
            f"{info['serverInfo'].get('version', '')}, {len(tools)} tools, "
            + ("with the desktop" if desktop else "headless (no desktop)"),
        )
        stamp = f"sandboxctl-test-{int(time.time())}"
        text, _, err = s.tool("shell", command=f"echo {stamp}; uname -m; whoami")
        check(not err and stamp in text, "shell: " + " | ".join(text.strip().splitlines()[-2:])[:80])
        if desktop:
            _, images, err = s.tool("screenshot")
            check(images > 0 and not err, "screenshot of the desktop")
        rec = status.get("recording") or {}
        if desktop and rec:
            for _ in range(15):  # a monitor just started has not seen the recorder's first file yet
                if rec.get("alive"):
                    break
                time.sleep(2)
                rec = recording(remote) or rec
            check(bool(rec.get("alive")), "the monitor is recording the screen")
        for _ in range(15):  # the monitor copies the journals every few seconds
            code, body = remote.get("/monitor/log?since=10m")
            if code != 200 or stamp in body:
                break
            time.sleep(2)
        check(
            code == 200 and stamp in body,
            "the monitor has the shell command in its journal",
            "the record kept outside the sandbox is not being written",
        )
    except Exception as e:
        check(False, f"MCP: {type(e).__name__}: {e}")
    s.close()
    return desktop, failures
