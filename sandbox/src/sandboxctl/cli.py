"""Command-line parsing and dispatch."""

from __future__ import annotations

import argparse
import sys
from typing import cast

from . import VERSION, options
from .accounts import AGENTS, LOGIN_METHODS, cmd_login
from .audit import cmd_audit
from .build import cmd_build
from .common import CliError
from .configuration import Configuration
from .connect import cmd_connect
from .images import DEFAULT_TAG, PUBLIC_IMAGE
from .init import cmd_init
from .keys import cmd_key
from .lifecycle import cmd_logs, cmd_remove, cmd_start, cmd_status, cmd_stop, cmd_upgrade
from .snapshot import cmd_snapshot
from .testing.runner import cmd_test

HELP_TEXT = """sandboxctl - turn the agents' workstation into a Docker image, check it, and prepare a place to run it.

    sandboxctl snapshot                 read this machine: the versions to reproduce, and what stays out
    sandboxctl build [-t TAG] [--push]  build the image from sandbox/Dockerfile, then audit it
                 [--flavor desktop|headless|all]   with the GNOME desktop (default), without it, or both
                 [--platform linux/amd64,linux/arm64]  for PCs and for Apple Silicon Macs under one tag
    sandboxctl audit IMAGE              prove that no account, key or personal trace is inside an image
    sandboxctl init DIR --domain D ...  write a ready-to-run deployment: compose file, nginx reverse proxy
                                        (jonasal/nginx-certbot) with API-key authentication, secrets
    sandboxctl init DIR --local         the same for a test on this machine: https://localhost, local CA
                                        (run in a terminal, init asks what it needs: where, and how Claude
                                        Code and Codex log in: subscription or API key)
    sandboxctl login DIR [claude|codex] choose or change the login of the agents, and log in
    sandboxctl key DIR add|list|revoke  manage the API keys of a deployment (sync: take $SANDBOX_API_KEY)
    sandboxctl start DIR | stop DIR | status DIR      switch a deployment on and off (its data is kept), see it
    sandboxctl upgrade DIR | logs DIR | remove DIR    newer images, the containers' logs, delete it for good
    sandboxctl connect DIR              how to reach a deployment from Claude Code, Claude Desktop, Codex, curl
    sandboxctl test DIR [--agent claude|codex] [--model M]   check that it works: ten jobs for the agent inside

The image is built from a list (the Dockerfile and manifest.json), not copied from the disk: nothing that is on
this machine gets in unless it is named there, which is how the user's applications and accounts stay out.
Standard library only.
"""


def main(argv: list[str]) -> int:
    """Run the command."""
    configuration = Configuration.from_env()
    p = argparse.ArgumentParser(
        prog="sandboxctl",
        description=HELP_TEXT.split("\n\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=HELP_TEXT.split("\n\n", 1)[1],
    )
    p.add_argument("--version", action="version", version=f"sandboxctl {VERSION}")
    sub = p.add_subparsers(dest="cmd", metavar="command")
    s = sub.add_parser("snapshot", help="read this machine: versions to reproduce, and what stays out")
    s.add_argument("--dry-run", action="store_true", help="show, do not write manifest.json")
    s = sub.add_parser("build", help="build the image, then audit it")
    s.add_argument(
        "-t",
        "--tag",
        default=DEFAULT_TAG,
        help=f"image name (default {DEFAULT_TAG}); use registry/user/name:tag to push it",
    )
    s.add_argument("--push", action="store_true", help="push the image after a successful audit")
    s.add_argument(
        "--tag-exact",
        action="store_true",
        help="tag the one image selected by --only and --flavor exactly "
        "as -t says (what the release workflow does per architecture)",
    )
    s.add_argument(
        "--only",
        choices=["both", "plain", "cuda"],
        default="both",
        help="which image to build: plain (TAG), cuda (TAG-cuda), or both (default)",
    )
    s.add_argument(
        "--flavor",
        choices=["desktop", "headless", "all"],
        default="desktop",
        help="with the GNOME desktop (default), headless (no desktop, no screen: TAG-headless, "
        "TAG-cuda-headless; agents work in the shell, tasks are recorded as terminal sessions), "
        "or all (both)",
    )
    s.add_argument(
        "--platform",
        metavar="LIST",
        help="build for these platforms, e.g. linux/amd64,linux/arm64 (Apple "
        "Silicon Macs, ARM servers): one image per tag that each machine pulls in its own architecture; "
        "foreign ones are emulated (QEMU binfmt: docker run --privileged --rm tonistiigi/binfmt --install "
        "arm64) and need Docker's containerd image store. Default: this machine's",
    )
    s.add_argument("--no-3d", action="store_true", help="leave Blender, FreeCAD and OpenSCAD out (smaller image)")
    s.add_argument("--no-cache", action="store_true")
    s.add_argument("--no-audit", action="store_true")
    s = sub.add_parser("audit", help="check that no account, key or personal trace is inside an image")
    s.add_argument("image")
    s.add_argument("--platform", help="the platform to check in a multi-platform image, e.g. linux/arm64")
    s.add_argument("--deny", action="append", metavar="WORD", help="one more name that must not appear (repeatable)")
    s = sub.add_parser("init", help="write a deployment directory: compose, nginx reverse proxy, secrets")
    s.add_argument("dir")
    s.add_argument("--domain", help="public host name of the sandbox, e.g. sandbox.example.org")
    s.add_argument(
        "--local",
        action="store_true",
        help="a test on this machine: https://localhost with a local CA, "
        "reachable from this machine only, on free ports; no domain, email or open ports needed",
    )
    s.add_argument("--email", help="contact address for Let's Encrypt")
    s.add_argument(
        "--image",
        default=PUBLIC_IMAGE,
        help=f"the sandbox image to run (default {PUBLIC_IMAGE}; also "
        ":cpu-headless without the desktop, :cuda and :cuda-headless for hosts with an NVIDIA card, or "
        "one you built)",
    )
    s.add_argument(
        "--cuda",
        action="store_true",
        help="x86-64 with an NVIDIA card: the image with the CUDA toolkit, and "
        "the card given to the sandbox (the same as --gpu with :cuda)",
    )
    s.add_argument(
        "--headless", action="store_true", help="the image without the desktop (:cpu-headless, :cuda-headless)"
    )
    s.add_argument("--name", help="name of this sandbox (default: the folder's name)")
    s.add_argument(
        "--gpu",
        action="store_true",
        help="give the sandbox the host's NVIDIA card (needs the NVIDIA "
        "Container Toolkit); without it the sandbox never uses the card",
    )
    s.add_argument(
        "--local-ca",
        action="store_true",
        help="test setup: certificates from a local CA, no Let's Encrypt (works for localhost)",
    )
    s.add_argument("--staging", action="store_true", help="use Let's Encrypt's staging server while trying things out")
    s.add_argument("--resolution", default="1920x1080", help="size of the virtual monitor (default 1920x1080)")
    s.add_argument("--tz", help="time zone of the sandbox (default: this machine's, else UTC)")
    s.add_argument("--http-port", type=int, help="default 80 (--local: 80 if free, else from 8080)")
    s.add_argument("--https-port", type=int, help="default 443 (--local: 443 if free, else from 8443)")
    s.add_argument("--bind", help="address the proxy listens on (default 0.0.0.0; --local: 127.0.0.1)")
    s.add_argument(
        "--claude",
        choices=LOGIN_METHODS,
        help="how Claude Code logs in: subscription (browser login "
        "after the start, or a `claude setup-token` token), api-key ($ANTHROPIC_API_KEY), none; asked if omitted",
    )
    s.add_argument(
        "--codex",
        choices=LOGIN_METHODS,
        help="how Codex logs in: subscription (ChatGPT, device login "
        "after the start), api-key ($OPENAI_API_KEY), none; asked if omitted",
    )
    s.add_argument("--start", action="store_true", help="start it at once (and do the subscription logins)")
    s.add_argument("--no-start", action="store_true", help="do not ask whether to start it")
    s.add_argument("--force", action="store_true")
    s = sub.add_parser(
        "login", help="choose or change how Claude Code and Codex log in (subscription or API key), and log in"
    )
    s.add_argument("dir")
    s.add_argument("agent", nargs="?", choices=["claude", "codex"])
    s.add_argument("--method", choices=LOGIN_METHODS, help="asked if omitted")
    s.add_argument("--status", action="store_true", help="only show which accounts the sandbox has")
    s = sub.add_parser("key", help="manage the API keys of a deployment")
    s.add_argument("dir")
    s.add_argument(
        "action",
        choices=["add", "list", "revoke", "sync"],
        help="sync: make the key NAME (default admin) equal to $SANDBOX_API_KEY (e.g. from a .env)",
    )
    s.add_argument("name", nargs="?")
    s.add_argument("--value", help="add: use this key instead of generating one")
    s.add_argument("--rotate", action="store_true", help="add: replace the key of that name")
    s.add_argument("--show", action="store_true", help="list: print the keys in full")
    s = sub.add_parser("connect", help="how to reach a deployment from Claude Code, Codex, curl")
    s.add_argument("dir")
    s.add_argument("--key", help="name of the API key to use (default: admin)")
    s.add_argument("--show", action="store_true", help="print the key itself instead of $SANDBOX_API_KEY")
    for name, text in (
        ("start", "start a deployment (docker compose up -d) and wait until it is ready"),
        ("stop", "stop a deployment and the containers of its tasks; files, logins and records are kept"),
        ("status", "what is running, at which address, with which accounts"),
    ):
        s = sub.add_parser(name, help=text)
        s.add_argument("dir")
    s = sub.add_parser("upgrade", help="move a deployment to the images of this sandboxctl's release; data is kept")
    s.add_argument("dir")
    s.add_argument("--image", help="the image to move to instead (any tag)")
    s = sub.add_parser("remove", help="delete a deployment for good: containers, volumes, its folder")
    s.add_argument("dir")
    s.add_argument("-y", "--yes", action="store_true", help="do not ask")
    s = sub.add_parser("logs", help="the containers' logs (docker compose logs)")
    s.add_argument("dir")
    s.add_argument("service", nargs="*", help="sandbox, monitor, launcher, proxy (default: all)")
    s.add_argument("-f", "--follow", action="store_true")
    s.add_argument("--tail", type=int, default=100)
    s = sub.add_parser(
        "test",
        help="check that a sandbox works: proxy, key, MCP, monitor, then ten jobs for its agent",
        description="Checks a running sandbox from outside, as a client would. First what needs no "
        "agent (address, API key, MCP tools, a shell command, the screen, the monitor's record); then "
        "ten ordinary jobs given to the agent inside, each in an MCP session of its own: an equation, "
        "a Word report, a 3D building from coordinates, a spreadsheet, slides, a CAD part, a web page, "
        "a data analysis, a program with tests, a Blender scene. A job passes when the agent "
        "answered and the files asked for are in out/.",
    )
    s.add_argument("dir", nargs="?", help="the deployment directory (its address and key are read from it)")
    s.add_argument(
        "--url",
        help="instead of DIR: the address of a sandbox elsewhere, e.g. https://sandbox.example.org "
        "(its API key in $SANDBOX_API_KEY)",
    )
    s.add_argument("--cacert", help="--url of a test deployment: its local-ca.pem")
    s.add_argument(
        "--agent",
        choices=sorted(AGENTS),
        help="which agent does the jobs (default: the one that is logged in; Claude Code when both are)",
    )
    s.add_argument(
        "--model",
        help="its model, e.g. claude-opus-5-5, claude-sonnet-5-5, claude-haiku-5-5 for "
        "--agent claude; gpt-6.2-sol, gpt-6.1-terra for --agent codex (default: the "
        "sandbox's own choice)",
    )
    s.add_argument("--only", metavar="N,N", help="only these jobs, e.g. 1,4,9 (see --list)")
    s.add_argument(
        "-j",
        "--jobs",
        type=int,
        default=1,
        help="how many jobs at a time (default 1; each one is a container of up to SANDBOX_WORKER_MEMORY)",
    )
    s.add_argument("--timeout", type=int, default=45, metavar="MIN", help="minutes to wait for one job (default 45)")
    s.add_argument("--quick", action="store_true", help="only the checks that need no agent (a few seconds, no tokens)")
    s.add_argument("--list", action="store_true", help="list the ten jobs and stop")
    args = p.parse_args(argv)
    if not args.cmd:
        p.print_help()
        return 0
    try:
        if args.cmd == "snapshot":
            return cmd_snapshot(cast(options.SnapshotOptions, args))
        if args.cmd == "build":
            return cmd_build(configuration, cast(options.BuildOptions, args))
        if args.cmd == "audit":
            return cmd_audit(configuration, cast(options.AuditOptions, args))
        if args.cmd == "init":
            return cmd_init(configuration, cast(options.InitOptions, args))
        if args.cmd == "login":
            return cmd_login(configuration, cast(options.LoginOptions, args))
        if args.cmd == "key":
            return cmd_key(configuration, cast(options.KeyOptions, args))
        if args.cmd == "connect":
            return cmd_connect(configuration, cast(options.ConnectOptions, args))
        if args.cmd == "upgrade":
            return cmd_upgrade(configuration, cast(options.UpgradeOptions, args))
        if args.cmd == "remove":
            return cmd_remove(configuration, cast(options.RemoveOptions, args))
        if args.cmd == "logs":
            return cmd_logs(configuration, cast(options.LogsOptions, args))
        if args.cmd == "test":
            return cmd_test(configuration, cast(options.TestOptions, args))
        lifecycle = {"start": cmd_start, "stop": cmd_stop, "status": cmd_status}
        return lifecycle[args.cmd](configuration, cast(options.DirectoryOptions, args))
    except CliError as error:
        print(f"sandboxctl: {error}", file=sys.stderr)
        return error.code
