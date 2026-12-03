"""Screenshot views and coordinate mapping."""

from .instructions import feedback_default
from .models import Monitor, Session, ToolError, View, Wire, rpc


def add_view(session: Session, shot: Wire) -> View:
    """Retain the mapping for a returned screenshot."""
    session.view_n += 1
    vid = f"v{session.view_n}"
    rx, ry, rw, rh = shot["region"]
    session.views[vid] = View(
        vid,
        shot["monitor"],
        rx,
        ry,
        rw,
        rh,
        shot["sx"],
        shot["sy"],
        shot["width"],
        shot["height"],
        [rx, ry, rw, rh] == [0, 0, *list(shot["monitor_size"])],
        shot.get("_max_side"),
    )
    session.view_order.append(vid)
    for old in session.view_order[:-40]:
        session.views.pop(old, None)
    session.view_order = session.view_order[-40:]
    return session.views[vid]


def get_view(session: Session, vid: str | None = None, *, required: bool = True) -> View | None:
    """Find a view by id or the latest view."""
    if vid in (None, ""):
        if session.view_order:
            return session.views[session.view_order[-1]]
        if required:
            raise ToolError(
                "no screenshot taken yet in this session: call `screenshot` first so the "
                "coordinates have an image to refer to"
            )
        return None
    if vid not in session.views:
        raise ToolError(
            f"unknown view {vid!r}; known views: {', '.join(session.view_order[-8:]) or 'none'} (take a new screenshot)"
        )
    return session.views[vid]


def to_monitor(session: Session, args: Wire, x: float, y: float) -> tuple[Monitor, float, float]:
    """(monitor, px, py) for a coordinate given in the caller's chosen view."""
    if args.get("view") == "screen":
        return args.get("monitor"), float(x), float(y)
    v = get_view(session, args.get("view"))
    assert v is not None
    if not (-2 <= x <= v.w + 2 and -2 <= y <= v.h + 2):
        raise ToolError(
            f"({x}, {y}) is outside view {v.id} ({v.w}x{v.h} px). Coordinates must be "
            "pixels of the screenshot image; take a new screenshot if unsure."
        )
    return v.monitor, v.rx + float(x) * v.sx, v.ry + float(y) * v.sy


# ------------------------------------------------------------------ screenshots
def shoot(
    session: Session,
    monitor: Monitor = None,
    region: list[float] | None = None,
    max_side: int | None = None,
    wait: Wire | None = None,
) -> tuple[Wire, View]:
    """Request a screenshot and store its view."""
    params: Wire = {"monitor": monitor, "region": region, "wait": wait}
    if max_side is not None:
        params["max_side"] = max_side
        if max_side == 0:
            params["max_pixels"] = 0
    shot = rpc(session, "screenshot", **params)
    shot["_max_side"] = max_side
    return shot, add_view(session, shot)


def describe(shot: Wire, view: View, note: str | None = None) -> str:
    """Describe the image and its coordinate system."""
    mons = shot.get("monitors") or []
    me = next((m for m in mons if m["index"] == view.monitor), None) or {}
    scale = view.sx
    line = (
        f"view {view.id}: monitor {view.monitor} ({me.get('connector', '?')}, "
        f"{me.get('width', '?')}x{me.get('height', '?')}"
        f"{', primary' if me.get('primary') else ''}) "
    )
    if not view.full:
        line += f"region x={view.rx} y={view.ry} {view.rw}x{view.rh} of the monitor, "
    line += f"image {view.w}x{view.h} px"
    line += f", 1 image px = {scale:.2f} screen px" if abs(scale - 1) > 0.01 else ", native resolution"
    lines = [(note + " " if note else "") + line + ". Coordinates for other tools = pixels of this image."]
    others = [m for m in mons if m["index"] != view.monitor]
    if others:
        lines.append(
            "Other monitors: "
            + "; ".join(
                f"{m['index']} = {m['connector']} {m['width']}x{m['height']} at desktop ({m['x']},{m['y']})"
                for m in others
            )
            + " (use `monitor` to capture them)."
        )
    sh = shot.get("shell") or {}
    bits = []
    foc = sh.get("focused")
    if foc:
        bits.append(f"focused window: {foc.get('title')!r} [{foc.get('wm_class')}] on monitor {foc.get('monitor')}")
    ptr = sh.get("pointer")
    if ptr and me:
        px = (ptr[0] - me.get("x", 0)) * me.get("scale", 1)
        py = (ptr[1] - me.get("y", 0)) * me.get("scale", 1)
        if view.rx <= px < view.rx + view.rw and view.ry <= py < view.ry + view.rh:
            bits.append(f"pointer at ({(px - view.rx) / view.sx:.0f}, {(py - view.ry) / view.sy:.0f})")
        else:
            bits.append("pointer is outside this view")
    if sh.get("overview"):
        bits.append("Activities overview is open")
    if sh.get("locked"):
        bits.append("SCREEN IS LOCKED")
    if bits:
        lines.append("; ".join(bits) + ".")
    return "\n".join(lines)


def image_block(shot: Wire) -> Wire:
    """Encode an image result block."""
    return {"type": "image", "data": shot["data"], "mimeType": shot["mime"]}


def after_shot(
    session: Session, args: Wire, monitor: Monitor = None, *, default: bool = True, full: bool = False
) -> list[Wire]:
    """Post-action screenshot with the same framing as the view the action referred to."""
    want = args.get("screenshot")
    if want is None:
        want = default and feedback_default(session.cfg, session.environ)
    if not want:
        return []
    wait = {}
    if args.get("wait_ms"):
        wait["settle_ms"] = int(args["wait_ms"])
        wait["max_ms"] = int(args["wait_ms"]) + session.cfg["stable_max_ms"]
    base = None
    if args.get("view") not in (None, "", "screen"):
        base = session.views.get(args["view"])
    if base is None:
        base = get_view(session, required=False)
    if full:
        base = None
    if base is not None and (monitor is None or monitor == base.monitor):
        region = None if base.full else [base.rx, base.ry, base.rw, base.rh]
        shot, view = shoot(session, base.monitor, region, base.max_side, wait or {})
    else:
        shot, view = shoot(session, monitor, None, None, wait or {})
    return [{"type": "text", "text": describe(shot, view, "After the action:")}, image_block(shot)]
