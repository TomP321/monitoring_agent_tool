"""The log command."""

import json
import os
import sys
from argparse import Namespace

from .common import Entry, default_path
from .filters import make_filter, parse_when
from .reading import collect, files, follow
from .rendering import print_entries
from .summary import format_summary


def main(args: Namespace) -> int:
    """`pcctl log`: reads the files directly, so it also works while the daemon is stopped."""
    path = default_path()
    if args.path:
        print(path)
        return 0
    try:
        since = parse_when(args.since) if args.since else None
        until = parse_when(args.until) if args.until else None
    except ValueError as error:
        print(f"pcctl: {error}", file=sys.stderr)
        return 2
    keep = make_filter(
        agent=args.agent,
        ops=args.op,
        acts=args.acts,
        errors=args.errors,
        grep=args.grep,
        since=since,
        until=until,
        kinds=getattr(args, "kind", None),
    )
    limit = args.lines
    if limit is None:  # a period or a summary means "all of it", a bare `pcctl log` the latest screenful
        limit = 0 if (since is not None or until is not None or args.summary) else 40
    entries = collect(keep, limit=max(0, limit), since=since, path=path)
    color = bool(sys.stdout.isatty() and not os.environ.get("NO_COLOR"))
    if args.summary:
        print(format_summary(entries, color=color))
        return 0
    emit_state: dict[str, str] = {}

    def emit(batch: list[Entry]) -> None:
        if args.json:
            for e in batch:
                sys.stdout.write(json.dumps(e, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        else:
            print_entries(batch, color=color, state=emit_state)

    emit(entries)
    if not args.follow:
        if not entries and not args.json:
            print("No operations recorded" + (" match these filters." if files(path) else f" yet ({path})."))
        return 0
    try:
        for e in follow(path):
            if keep(e):
                emit([e])
    except KeyboardInterrupt:
        pass
    return 0
