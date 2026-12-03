from __future__ import annotations

import errno
import os
import re
import shlex
import socket
from importlib import resources
from pathlib import Path

from .accounts import AGENTS, apply_accounts, choose_login
from .common import CliError, _write, ask, ask_text, interactive, out
from .deployment import KEY_RE, ApiKey, Deployment, DeploymentSettings, new_key
from .engine import gpu_mode, project_dir, worker_limits
from .images import pick_image
from .options import InitOptions

PROXY_IMAGE = "jonasal/nginx-certbot:6.2.0-nginx1.31.9-alpine"


def template(name: str) -> str:
    return resources.files("sandboxctl.templates").joinpath(name).read_text(encoding="utf-8")


def host_tz() -> str:
    """This machine's time zone name (Europe/Rome), so that the sandbox's clock and file times match."""
    try:
        with Path("/etc/timezone").open(encoding="utf-8") as f:
            tz = f.read().strip()
        if tz:
            return tz
    except OSError:
        pass
    link = str(Path("/etc/localtime").resolve())
    return link.split("/zoneinfo/", 1)[1] if "/zoneinfo/" in link else "UTC"


def port_free(port: int, host: str = "127.0.0.1") -> bool:
    for _fam, addr in ((socket.AF_INET, host), (socket.AF_INET6, "::1")):
        try:
            with socket.create_connection((addr, port), timeout=0.5):
                return False  # something answers there
        except OSError:
            pass
    for fam, addr in ((socket.AF_INET, host), (socket.AF_INET6, "::1")):
        s = socket.socket(fam, socket.SOCK_STREAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((addr, port))
        except OSError as e:
            if e.errno == errno.EADDRINUSE:
                return False
            continue  # no IPv6 here, or a port below 1024: Docker binds it as root
        finally:
            s.close()
    return True


def pick_port(preferred: int, fallback: int, taken: tuple[int, ...] = ()) -> int:
    """The preferred port when nothing listens on it, else the first free one from fallback on."""
    for p in [preferred, *list(range(fallback, fallback + 100))]:
        if p not in taken and port_free(p):
            return p
    raise CliError(f"no free port found near {fallback}")


def cmd_init(args: InitOptions) -> int:
    deployment = Deployment.from_dir(args.dir)
    d = deployment.path
    args.image = pick_image(args.image, args.cuda, args.headless)
    args.gpu = args.gpu or args.cuda
    if (d / "compose.yaml").exists() and not args.force:
        raise CliError(f"{d} already holds a deployment (use --force to rewrite its files; keys and accounts are kept)")
    if not args.local and not args.domain and interactive():
        choice = ask(
            "Where will this sandbox be reached?",
            [
                "on this machine, to try it out (https://localhost, local certificate, no domain needed)",
                "on a public domain (certificate from Let's Encrypt)",
            ],
        )
        if choice == 0:
            args.local = True
        else:
            args.domain = ask_text(
                "Domain name (it must point to this host, ports 80 and 443 open)",
                check=r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+",
            )
            if not args.email and not args.local_ca:
                args.email = ask_text("E-mail for Let's Encrypt", check=r"[^@\s]+@[^@\s]+\.[^@\s]+")
    if args.local:
        # A sandbox to try things on this machine: https://localhost, certificate from a local CA, reachable
        # from this machine only, on 443/80 or, when those are taken, on the first free ports from 8443/8080.
        args.domain = args.domain or "localhost"
        args.local_ca = True
        args.bind = args.bind or "127.0.0.1"
        if args.https_port is None:
            args.https_port = pick_port(443, 8443)
        if args.http_port is None:
            args.http_port = pick_port(80, 8080, taken=(args.https_port,))
    if not args.domain:
        raise CliError(
            "--domain is required (the public host name of the sandbox), or --local for a test on this machine"
        )
    args.http_port = 80 if args.http_port is None else args.http_port
    args.https_port = 443 if args.https_port is None else args.https_port
    args.bind = args.bind or "0.0.0.0"
    args.tz = args.tz or host_tz()
    if not re.fullmatch(r"[A-Za-z0-9.-]+", args.domain):
        raise CliError("--domain must be a host name, e.g. sandbox.example.org (or localhost with --local-ca)")
    if not args.local_ca and (not args.email or "@" not in args.email):
        raise CliError(
            "--email is required: Let's Encrypt wants a contact address (or use --local-ca for a test without "
            "a public name)"
        )
    # The name is also the Docker Compose project: two deployments with one name would share containers and
    # volumes (and `down -v` in one would wipe the other). Default: the folder's name.
    name = args.name or (re.sub(r"[^a-z0-9_-]+", "-", d.name.lower()).strip("-_") or "sandbox")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", name):
        raise CliError(
            "--name: lower-case letters, digits, dashes and underscores only (it names the Docker Compose project)"
        )
    other = project_dir(name)
    if other and other.resolve() != d.resolve():
        raise CliError(f"the name '{name}' is already used by the sandbox in {other}: give this one another --name")
    d.mkdir(parents=True, exist_ok=True)
    settings = DeploymentSettings(
        name=name,
        image=args.image,
        domain=args.domain,
        resolution=args.resolution,
        timezone=args.tz,
        email=args.email or "nobody@example.org",
        staging=args.staging,
        local_ca=args.local_ca,
        bind=args.bind,
        http_port=args.http_port,
        https_port=args.https_port,
        gpu=args.gpu,
    )
    deployment.write_env(settings, worker_limits())
    _write(d / "compose.yaml", template("compose.yaml") % {"proxy_image": PROXY_IMAGE})
    if args.gpu:
        mode = gpu_mode()
        if mode is None:
            out(
                "Note: --gpu, but Docker shows no NVIDIA card (no NVIDIA runtime, no CDI device): install the NVIDIA "
                "Container Toolkit, then start the sandbox."
            )
        _write(d / "compose.gpu.yaml", template("compose.gpu-cdi.yaml" if mode == "cdi" else "compose.gpu.yaml"))
    _write(
        d / "nginx" / "user_conf.d" / "sandbox.conf", template("sandbox.conf") % {"domain": args.domain, "cert": name}
    )
    accounts = d / "secrets" / "accounts.env"
    if not accounts.exists():
        _write(accounts, template("accounts.env"), 0o600)
    keys = deployment.read_keys()
    created = None
    env_key = (os.environ.get("SANDBOX_API_KEY") or "").strip()
    if env_key:
        if not KEY_RE.fullmatch(env_key):
            raise CliError("SANDBOX_API_KEY: at least 24 characters of letters, digits, - and _")
        if keys.get("admin") != ApiKey("admin", env_key):
            keys["admin"] = ApiKey("admin", env_key)
            out("API key 'admin': the one in SANDBOX_API_KEY (.env)")
    elif not keys:
        created = new_key()
        keys["admin"] = ApiKey("admin", created)
    deployment.write_keys(keys)
    deployment.launcher_token()
    _write(d / ".gitignore", "secrets/\nnginx/keys/\nlocal-ca*.pem\nrecords/\nsessions/\ntest-results/\n")
    for sub in ("records", "sessions"):  # written by the monitor container, which runs as uid 1000
        path = d / sub
        path.mkdir(parents=True, exist_ok=True)
        if os.getuid() == 0:
            os.chown(path, 1000, 1000)
        elif os.getuid() != 1000:
            (path).chmod(0o777)
    pending = [
        p for p in (choose_login(deployment, "claude", args.claude), choose_login(deployment, "codex", args.codex)) if p
    ]
    if not args.gpu:
        out(
            "Graphics card: not used (the default). Desktop and 3D are drawn by the CPU; add --gpu to give the "
            "sandbox the host's NVIDIA card."
            + (
                " The CUDA toolkit is there, but without --gpu it has no card to run on."
                if "cuda" in args.image.rpartition(":")[2]
                else ""
            )
        )
    if args.gpu and "cuda" not in args.image.rpartition(":")[2]:
        out(
            f"Note: --gpu with {args.image}: the card will be used by Blender and video encoding; for work that "
            "needs the CUDA toolkit use the -cuda image."
        )
    out(
        f"Deployment written to {d}\n"
        f"  compose.yaml{' + compose.gpu.yaml' if args.gpu else ''}, .env, nginx/user_conf.d/sandbox.conf, secrets/,\n"
        f"  records/ (the monitor's copies, videos included) and sessions/ (one folder per MCP session)\n"
    )
    env_now = deployment.env()
    logins = {ag: env_now.get(AGENTS[ag].env, "") for ag in AGENTS}
    if any(logins.values()):
        out(
            "1. Accounts: "
            + ", ".join(f"{AGENTS[ag].title} {m or 'not chosen'}" for ag, m in logins.items())
            + (
                f" (the subscription login{'s' if len(pending) > 1 else ''} happen{'' if len(pending) > 1 else 's'} "
                "once the sandbox runs)"
                if pending
                else ""
            )
        )
    else:
        out(
            f"1. Accounts: none chosen yet; `sandboxctl login {shlex.quote(args.dir)}` asks how Claude Code and "
            "Codex log in (subscription or API key)."
        )
    if args.local_ca:
        where = "this machine only" if args.bind.startswith("127.") else f"{args.bind}"
        out(
            f"2. Test setup: https://{args.domain}"
            + ("" if args.https_port == 443 else f":{args.https_port}")
            + f", reachable from {where}; certificate from a local CA\n"
            "   (after the start, `sandboxctl connect` saves it as local-ca.pem and shows how clients trust it)."
        )
    else:
        out(
            f"2. DNS: point {args.domain} to this host; ports {args.http_port} and {args.https_port} must be "
            "reachable from the internet\n   (Let's Encrypt checks port 80)."
        )
    out(
        f"3. Start: cd {shlex.quote(str(d))} && docker compose up -d"
        + (f", then `sandboxctl login {shlex.quote(args.dir)}` for the subscription logins" if pending else "")
    )
    if created:
        out(
            f"\nAPI key 'admin' (shown once more with `sandboxctl key {shlex.quote(args.dir)} list --show`):\n  {created}"
        )
    out(f"\nThen `sandboxctl connect {shlex.quote(args.dir)}` prints the commands for Claude Code and Codex.")
    if args.start or (
        interactive()
        and not args.no_start
        and ask("\nStart the sandbox now?", ["yes" + (" and log in" if pending else ""), "no, later"]) == 0
    ):
        apply_accounts(d, pending)
    return 0
