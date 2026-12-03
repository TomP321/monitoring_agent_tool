from __future__ import annotations

import signal
import sys

from .cli import main


def entrypoint() -> None:
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    sys.exit(main(sys.argv[1:]))


if __name__ == "__main__":
    entrypoint()
