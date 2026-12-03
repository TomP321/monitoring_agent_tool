"""Human-readable installation health checks."""

import time
from typing import Any

from .. import __version__
from ..client import Client
from .command import run
from .configuration import load


def request(client: Client, method: str, **params: object) -> Any:  # noqa: ANN401 - daemon JSON response
    """Read the daemon's diagnostic response."""
    return client.call(method, **params)


def doctor() -> int:
    """Human-readable health check of every layer, including a live capture."""
    settings = load()
    print(f"pcctl {__version__} — {settings.base.root}")
    rep = run(settings, quiet=True, check=True)
    for kind, what in rep.lines:
        print(f"[{kind}] {what}")
    from ..client import Client

    try:
        c = Client("doctor")
        st = request(c, "status")
        print(
            f"[ok] daemon: pid {st['pid']}, up {st['uptime_s']} s, session "
            f"{'open' if st['session_open'] else 'idle (opens on demand)'}"
        )
        t0 = time.monotonic()
        shot = request(c, "screenshot", encode="none")
        print(
            f"[ok] capture: monitor {shot['monitor']} {shot['monitor_size'][0]}x{shot['monitor_size'][1]} -> "
            f"{shot['width']}x{shot['height']} {shot['mime']} in {(time.monotonic() - t0) * 1000:.0f} ms"
        )
        for m in shot["monitors"]:
            print(
                f"     monitor {m['index']}: {m['connector']} {m['width']}x{m['height']} at ({m['x']},{m['y']}) "
                f"scale {m['scale']}{' primary' if m['primary'] else ''}"
            )
        print(
            f"[{'ok' if st['keymap_lookup'] else 'note'}] keyboard: layout lookup "
            f"{'available' if st['keymap_lookup'] else 'unavailable (Latin assumed)'}, active group {st['layout_group']}"
        )
        if st["perf"]:
            print("[ok] performance: " + request(c, "perf", kind="snapshot")["text"].replace("\n", "\n     "))
        else:
            print(f"[PROBLEM] performance sampler not running: {st.get('perf_error')}")
            rep.problems.append("perf")
        ov = st.get("overlay") or {}
        if not ov.get("enabled"):
            print("[note] band: switched off in the configuration (overlay: false)")
        elif ov.get("in_screenshots_until_login"):
            print(
                "[note] band: working; until the next logout/login (which loads the newer extension) "
                "agents also see it in their screenshots"
            )
        elif ov.get("supported") and not ov.get("per_monitor"):
            print(
                "[note] band: working, on every monitor at once; after the next logout/login (which loads the "
                "newer extension) only on the monitor an agent is using"
            )
        elif ov.get("supported"):
            print(
                f"[ok] band: ready ({', '.join(f'{k} {v}' for k, v in ov['colors'].items())}; try `pcctl overlay show`)"
            )
        else:
            print("[note] band: needs the updated GNOME extension, active after the next logout/login")
        jr = st.get("journal") or {}
        if jr.get("failing"):
            print(f"[PROBLEM] activity journal: cannot write {jr.get('path')}; operations are not being recorded")
            rep.problems.append("journal")
        elif jr.get("enabled"):
            print(
                f"[ok] activity journal: {jr.get('path')} (read it with `pcctl log`"
                f"{'' if jr.get('text') else '; typed text, commands and prompts are not recorded'}"
                f"{'' if jr.get('tools', True) else '; desktop use only'})"
            )
            try:
                found = request(c, "agents")["agents"]
                print(
                    f"[ok] agents: {len(found)} running"
                    + (f" ({', '.join(a['key'] for a in found[:6])})" if found else "")
                    + "; see `pcctl agents`, `pcctl panel`"
                )
            except Exception as e:
                print(f"[PROBLEM] agents: {e} (restart the daemon: systemctl --user restart pcctld)")
                rep.problems.append("agents")
        else:
            print("[note] activity journal: switched off in the configuration (journal: false)")
        if st.get("config_error"):
            print(f"[PROBLEM] config: {st['config_error']}")
    except Exception as e:
        print(f"[PROBLEM] daemon: {e}")
        rep.problems.append("daemon")
    pending = [w for k, w in rep.lines if k == "would fix"]
    if pending:
        print("\nRun `pcctl ensure` to apply the fixes listed above.")
    return 1 if rep.problems or pending else 0
