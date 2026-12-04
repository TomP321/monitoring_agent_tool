"""Coordinate the sandbox tests."""

from __future__ import annotations

import os
import re
import shlex
import time
from pathlib import Path

from ..accounts import AGENTS
from ..common import CliError, die, out, write_file
from ..configuration import Configuration
from ..connect import base_url, local_ca
from ..deployment import deployment_from_dir, read_env, read_keys
from ..options import TestOptions
from .jobs import TESTS
from .preflight import preflight
from .remote import Remote
from .results import TestResult, run_test, test_message


def cmd_test(configuration: Configuration, args: TestOptions) -> int:
    """Run the requested sandbox checks and jobs."""
    if args.list:
        out("The ten jobs of `sandboxctl test` (pick some with --only 1,4,9):")
        for i, t in enumerate(TESTS, 1):
            files = ", ".join(
                f"{n}× {p}" if n > 1 else p for p, n in ((w if isinstance(w, tuple) else (w, 1)) for w in t.files)
            )
            out(f"  {i:>2}  {t.name:<26} out/: {files}")
        return 0
    if args.url:
        d: Path | None = None
        env: dict[str, str] = {}
        base: str = args.url.rstrip("/")
        cafile: str | Path | None = args.cacert
        base = base[:-4] if base.endswith("/mcp") else base
        key: str | None = configuration.environ.get("SANDBOX_API_KEY") or die(
            "put the sandbox's API key in the environment: export SANDBOX_API_KEY=..."
        )
        where = Path.cwd() / "sandbox-test-results"
    elif args.dir:
        deployment = deployment_from_dir(args.dir)
        d = deployment.path
        env = read_env(deployment)
        keys = read_keys(deployment)
        env_key = configuration.environ.get("SANDBOX_API_KEY")
        key = env_key if env_key is not None and env_key in (entry.value for entry in keys.values()) else None
        key = (
            key
            or (keys["admin"].value if "admin" in keys else None)
            or next((entry.value for entry in keys.values()), None)
            or die(f"no API key in {d}: make one with `sandboxctl key {shlex.quote(args.dir)} add laptop`")
        )
        base, cafile = base_url(env), args.cacert or local_ca(configuration, d, env)
        for attempt in range(100):  # on its first start the proxy makes its Diffie-Hellman parameters, then its CA
            if cafile or env.get("NGINX_USE_LOCAL_CA") != "1":
                break
            if attempt == 0:
                out("Waiting for the proxy's first certificate (its first start takes a few minutes)...")
            time.sleep(3)
            cafile = local_ca(configuration, d, env)
        where = d / "test-results"
    else:
        raise CliError(
            "which sandbox? `sandboxctl test DIR`, or `sandboxctl test --url https://...` with SANDBOX_API_KEY set"
        )
    assert key is not None
    remote = Remote(base, key, cafile)

    out(f"Sandbox {base}\n\nWithout an agent:")
    desktop, failures = preflight(remote)
    if desktop is None:
        out("\nThe sandbox is not reachable: nothing else was tried.")
        return 1
    if args.quick:
        out(f"\n{'All good' if not failures else f'{failures} check(s) failed'} (--quick: the ten jobs were not run).")
        return 1 if failures else 0

    logins = {a: env.get(AGENTS[a].env, "") for a in AGENTS}
    agent = (
        args.agent or next((a for a in AGENTS if logins[a] not in ("", "none")), None) or ("claude" if not d else None)
    )
    if not agent:
        assert args.dir is not None
        raise CliError(
            f"no agent is logged in: `sandboxctl login {shlex.quote(args.dir)}` (or run the checks alone with --quick)"
        )
    if d and logins.get(agent) in ("", "none"):
        out(f"Note: {AGENTS[agent].title} has no login in {d}/.env; trying anyway.")
    try:
        chosen = sorted({int(x) for x in (args.only or "").replace(" ", "").split(",") if x}) or list(
            range(1, len(TESTS) + 1)
        )
        if not all(1 <= i <= len(TESTS) for i in chosen):
            raise ValueError
    except ValueError:
        raise CliError(f"--only takes numbers from 1 to {len(TESTS)}, e.g. --only 1,4,9 (see --list)") from None
    jobs = max(1, args.jobs)
    out(
        f"\n{len(chosen)} job(s) for {AGENTS[agent].title}, model {args.model or 'the sandbox default'}, "
        f"{'one at a time' if jobs == 1 else f'{jobs} at a time'}; each in an MCP session and a container of its own.\n"
        "They use the agent's account (on a subscription they count against its limits). Ctrl-C stops waiting,\n"
        "not the jobs already started.\n"
    )

    import concurrent.futures

    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder = where / (f"{stamp}-{agent}" + (f"-{re.sub(r'[^A-Za-z0-9._-]+', '_', args.model)}" if args.model else ""))
    results: dict[int, TestResult] = {}
    t0 = time.time()

    def one(i: int) -> tuple[int, TestResult]:
        """Execute one selected job."""
        test = TESTS[i - 1]
        out(f"  [{i:>2}] {test.name}: started")
        res = run_test(remote, test, agent, args.model, desktop=desktop, timeout_s=args.timeout * 60)
        cost = re.search(r"~\$[\d.]+", res.head)
        out(
            f"  [{i:>2}] {test.name}: " + ("ok  " if res.ok else "FAIL") + f"  {res.minutes:.1f} min, "
            f"{len(res.files)} file(s)"
            + (f", {cost.group(0)} at API prices" if cost else "")
            + "".join(f"\n         - {p}" for p in res.problems)
        )
        write_file(
            folder / f"{i:02d}-{test.name}.md",
            f"# {i}. {test.name}: {'ok' if res.ok else 'FAILED'}\n\n"
            f"- agent {agent}, model {args.model or 'default'}, {res.minutes:.1f} minutes\n"
            f"- MCP session `{res.session}`, task `{res.task}`\n"
            + "".join(f"- problem: {p}\n" for p in res.problems)
            + "\n## Asked\n\n"
            + test_message(test, desktop=desktop)
            + "\n\n## Answer\n\n"
            + (res.answer or "(none)")
            + "\n\n## Files in out/\n\n"
            + ("".join(f"- {f} ({size})\n" for f, size in res.files) or "(none)\n"),
        )
        return i, res

    try:
        with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
            for i, res in pool.map(one, chosen):
                results[i] = res
    except KeyboardInterrupt:
        out("\nInterrupted: the jobs already started go on in the sandbox (the `task` tool, action=list, shows them).")
        os._exit(130)
    passed = sum(1 for r in results.values() if r.ok)
    total = (time.time() - t0) / 60
    lines = [
        f"# sandboxctl test, {time.strftime('%Y-%m-%d %H:%M')}",
        "",
        f"Sandbox {base} ({'desktop' if desktop else 'headless'}), agent {agent}, model {args.model or 'default'}: "
        f"{passed} of {len(results)} passed in {total:.0f} minutes.",
        "",
        "| # | Job | Result | Minutes | Files | Session |",
        "|---|---|---|---|---|---|",
    ]
    lines += [
        f"| {i} | {r.name} | {'ok' if r.ok else 'FAILED: ' + '; '.join(r.problems)} | {r.minutes:.1f} | "
        f"{len(r.files)} | `{r.session}` |"
        for i, r in sorted(results.items())
    ]
    write_file(folder / "summary.md", "\n".join(lines) + "\n")
    out(
        f"\n{passed} of {len(results)} job(s) passed in {total:.0f} minutes"
        + (f"; {failures} check(s) without an agent failed" if failures else "")
        + "."
    )
    out(f"Answers and file lists: {folder}/")
    if d:
        out(
            f"The files the agents made, with screenshots, video and logs: {d / 'sessions'}/<session>/\n"
            "(the session of each job is in summary.md; the monitor completes a folder about two minutes after the job)."
        )
    return 0 if passed == len(results) and not failures else 1
