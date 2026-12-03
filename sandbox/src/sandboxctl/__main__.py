"""The executable entry point."""

from __future__ import annotations

import os
import sys

from .cli import main


def entrypoint() -> None:
    """Run the CLI and report its exit status."""
    try:
        code = main(sys.argv[1:])
        sys.stdout.flush()
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        code = 141
    sys.exit(code)


if __name__ == "__main__":
    entrypoint()
