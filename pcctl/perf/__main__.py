"""Run the standalone Linux telemetry sampler."""

import argparse
import json
import sys
import time

from . import PerfSampler, format_snapshot


def main() -> None:
    """Print Linux telemetry until interrupted or one sample is complete."""
    parser = argparse.ArgumentParser(
        prog=None if sys.version_info >= (3, 14) else "perf.py",
        description="Low-overhead performance sampling for Linux.",
    )
    parser.add_argument("--watch", action="store_true", help="sample every two seconds")
    parser.add_argument("--json", action="store_true", help="print each snapshot as JSON")
    args = parser.parse_args()
    sampler = PerfSampler()
    try:
        while True:
            snap = sampler.sample_now()
            print(json.dumps(snap) if args.json else format_snapshot(snap), flush=True)
            if not args.watch:
                break
            time.sleep(2)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
