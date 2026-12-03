"""Convert daemon requests to journal details."""

from .common import Detail, clip


def window_brief(win: object) -> Detail | None:
    """The two things worth remembering about a window: its title and its application."""
    if not isinstance(win, dict):
        return None
    out = {
        "title": clip(win.get("title") or "", 120),
        "app": win.get("wm_class") or win.get("app_id") or win.get("wm_class_instance") or "",
    }
    return out if out["title"] or out["app"] else None


def request_entry(
    method: str, params: Detail | None, result: object, *, text: bool = True
) -> tuple[str, Detail, Detail | None] | None:
    """Return the journal operation, details and focus for a daemon request."""
    p, r = params or {}, result if isinstance(result, dict) else {}
    if method == "screenshot":
        d: Detail = {"monitor": r.get("monitor", p.get("monitor"))}
        region, full = r.get("region") or p.get("region"), r.get("monitor_size")
        if region and (not full or list(region) != [0, 0, *list(full)]):
            d["region"] = [round(float(v)) for v in region]
        if r:
            d.update(size=[r.get("width"), r.get("height")], bytes=r.get("bytes"))
        if p.get("path"):
            d["path"] = p["path"]
        return "screenshot", d, window_brief((r.get("shell") or {}).get("focused"))
    if method == "clipboard_get":
        if "text" in r:
            d = {"kind": "text", "chars": len(r["text"])}
        elif "image" in r:
            d = {"kind": r.get("mime") or "image", "bytes": len(r["image"]) * 3 // 4}
        else:
            d = {"kind": "empty"} if result is not None else {}
        return "clipboard_get", d, None
    if method == "clipboard_set":
        value = str(p.get("text", ""))
        d = {"chars": len(value)}
        if text:
            d["text"] = clip(value)
        return "clipboard_set", d, None
    if method == "windows":
        action = p.get("action") or "list"
        if action in ("list", "state"):
            d = {"action": action}
            if isinstance(r.get("windows"), list):
                d["count"] = len(r["windows"])
            return "windows", d, None
        d = {"action": action}
        d.update({k: p[k] for k in ("id", "match", "state") if p.get(k) is not None})
        d.update({k: p[k] for k in ("x", "y", "width", "height") if p.get(k) not in (None, -1)})
        win = r.get("window") if isinstance(r.get("window"), dict) else None
        if win:
            d["id"] = win.get("id", d.get("id"))
            d.update(window_brief(win) or {})
        if result is not None and not r.get("ok"):
            d["applied"] = False
        return "window", d, None
    if method == "record":
        # The daemon records successful stops when the recording is finalized.
        action = p.get("action") or "status"
        if action == "start":
            d = {"action": "start"}
            if r:
                d.update(
                    id=r.get("id"),
                    monitor=r.get("monitor"),
                    size=[r.get("width"), r.get("height")],
                    fps=r.get("fps"),
                    limit_s=r.get("limit_s"),
                    path=r.get("path"),
                )
                if r.get("codec"):
                    d["codec"] = r["codec"]
            else:
                d.update({k: p[k] for k in ("monitor", "path") if p.get(k) is not None})
            return "record", d, None
        if action == "stop" and result is None:
            return "record", {"action": "stop", **({"id": p["id"]} if p.get("id") else {})}, None
        return None
    if method == "session" and p.get("action") in ("open", "close", "release"):
        return "session", {"action": p["action"]}, None
    if method == "shutdown":
        return "shutdown", {}, None
    return None
