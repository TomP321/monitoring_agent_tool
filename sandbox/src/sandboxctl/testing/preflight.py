"""Check the sandbox before running jobs."""

from __future__ import annotations

import json
import time
from typing import Any, cast

from ..common import out
from .remote import Remote, call_tool, close_session, open_session, post, remote_get, start_session


def recording(remote: Remote) -> dict[str, Any]:
    """Read the monitor recording status."""
    code, body = remote_get(remote, "/monitor/status")
    try:
        return cast(dict[str, Any], json.loads(body).get("recording") or {}) if code == 200 else {}
    except (ValueError, AttributeError):
        return {}


def preflight(remote: Remote) -> tuple[bool | None, int]:
    """Check the running sandbox before starting jobs.

    Returns:
        Desktop availability (None if unknown) and the failed check count.
    """
    failures = 0

    def check(*, good: bool, text: str, hint: str = "") -> bool:
        """Record the result of a check."""
        nonlocal failures
        failures += 0 if good else 1
        out(("  ok    " if good else "  FAIL  ") + text + ("" if good or not hint else f"\n        {hint}"))
        return good

    for unused_attempt in range(20):  # a proxy just started makes its certificate first
        code, body = remote_get(remote, "/healthz", key=False, timeout=15)
        if code == 200:
            break
        time.sleep(3)
    if not check(
        good=code == 200,
        text=f"{remote.base} answers",
        hint=f"got: {body[:200] or code}. Is it started? `sandboxctl start DIR`",
    ):
        return None, failures
    check(
        good=remote_get(remote, "/monitor/status", key=False)[0] == 401,
        text="without the API key the door is closed (401)",
    )
    code, body = remote_get(remote, "/monitor/status")
    if not check(
        good=code == 200,
        text="the API key opens it",
        hint=f"HTTP {code}: wrong key? see `sandboxctl key DIR list --show`",
    ):
        return None, failures
    try:
        status = json.loads(body)
    except ValueError:
        status = {}
    desktop, s = None, open_session(remote)
    try:
        handshake = start_session(s)
        tools = [t["name"] for t in cast(dict[str, Any], post(s, "tools/list"))["tools"]]
        desktop = "screenshot" in tools
        check(
            good={"shell", "files", "task"} <= set(tools),
            text=f"MCP: server {handshake['serverInfo'].get('title') or handshake['serverInfo']['name']} "
            f"{handshake['serverInfo'].get('version', '')}, {len(tools)} tools, "
            + ("with the desktop" if desktop else "headless (no desktop)"),
        )
        stamp = f"sandboxctl-test-{int(time.time())}"
        text, unused_images, err = call_tool(s, "shell", command=f"echo {stamp}; uname -m; whoami")
        check(good=not err and stamp in text, text="shell: " + " | ".join(text.strip().splitlines()[-2:])[:80])
        if desktop:
            unused_text, images, err = call_tool(s, "screenshot")
            check(good=images > 0 and not err, text="screenshot of the desktop")
        rec = status.get("recording") or {}
        if desktop and rec:
            for unused_attempt in range(15):  # a monitor just started has not seen the recorder's first file yet
                if rec.get("alive"):
                    break
                time.sleep(2)
                rec = recording(remote) or rec
            check(good=bool(rec.get("alive")), text="the monitor is recording the screen")
        for unused_attempt in range(15):  # the monitor copies the journals every few seconds
            code, body = remote_get(remote, "/monitor/log?since=10m")
            if code != 200 or stamp in body:
                break
            time.sleep(2)
        check(
            good=code == 200 and stamp in body,
            text="the monitor has the shell command in its journal",
            hint="the record kept outside the sandbox is not being written",
        )
    except Exception as e:
        check(good=False, text=f"MCP: {type(e).__name__}: {e}")
    close_session(s)
    return desktop, failures
