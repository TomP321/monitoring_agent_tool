"""Command dispatch and exit status."""

import sys

from .common import CliError, absolute_path
from .parser import build_parser


def main(argv: list[str]) -> int:
    """Dispatch one command and return its exit status."""
    parser = build_parser()
    args = parser.parse_args(argv)
    cmd = args.cmd
    if cmd is None:
        parser.print_help()
        return 0
    if cmd == "daemon":
        from ..daemon import main as daemon_main

        return daemon_main()
    if cmd == "mcp":
        if args.http:
            from ..gateway import main as gateway_main

            return gateway_main(args.http, no_auth=args.no_auth)
        from ..mcp import main as mcp_main

        return mcp_main()
    if cmd == "ensure":
        from ..ensure import main as ensure_main

        return ensure_main(quiet=args.quiet, check=args.check)
    if cmd == "doctor":
        from ..ensure import doctor

        return doctor()
    if cmd == "uninstall":
        from ..ensure import uninstall_main

        return uninstall_main(check=args.check)
    if cmd == "log":
        from .. import journal

        try:
            return journal.main(args)
        except BrokenPipeError:
            return 0
    if cmd == "task-view":
        from ..taskview import main as taskview_main

        return taskview_main(args.rest)
    if cmd == "task-run":
        from ..tasks import run_turn

        return run_turn(absolute_path(args.dir), args.n)
    if cmd == "panel":
        from ..panel import main as panel_main

        return panel_main(["--demo"] if args.demo else [])
    if cmd == "selftest":
        from ..selftest import main as selftest_main

        return selftest_main(args.monitor)
    from .requests import run_command

    try:
        return run_command(cmd, args)
    except CliError as e:
        print(f"pcctl: {e}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 0
