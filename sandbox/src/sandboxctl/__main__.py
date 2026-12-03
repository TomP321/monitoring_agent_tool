from __future__ import annotations

import os
import sys

from .cli import main


def entrypoint() -> None:
    # `sandboxctl ... | head` must end quietly. Not by restoring SIGPIPE's default action: that would also kill
    # the program when a server closes a connection it is writing to (a proxy reloading its certificate),
    # where Python must raise an error the caller handles.
    try:
        code = main(sys.argv[1:])
        sys.stdout.flush()
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())  # nothing more can be written there
        code = 141
    sys.exit(code)


if __name__ == "__main__":
    entrypoint()
