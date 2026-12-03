"""The task-view command."""

from .casting import cast
from .following import follow
from .windows import window


def main(argv: list[str]) -> int:
    """Parse the view command and select its output mode."""
    import argparse

    p = argparse.ArgumentParser(prog="pcctl task-view")
    p.add_argument("dir"), p.add_argument("n", type=int)
    p.add_argument("--linger", type=float, default=0.0)
    p.add_argument("--window", action="store_true", help="in a window of its own on the desktop")
    p.add_argument("--maximize", action="store_true")
    p.add_argument("--cast", metavar="FILE", help="write the view as a terminal recording (asciicast v2)")
    a = p.parse_args(argv)
    if a.cast:
        return cast(a.dir, a.n, a.cast)
    if a.window:
        return window(a.dir, a.n, a.linger, maximize=a.maximize)
    try:
        return follow(a.dir, a.n, a.linger)
    except KeyboardInterrupt:
        return 0
