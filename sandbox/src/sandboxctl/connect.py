"""Print client connection instructions."""

from __future__ import annotations

import json
import shlex
import shutil
from pathlib import Path

from .common import CliError, out, write_file
from .configuration import Configuration
from .deployment import deployment_from_dir, read_env, read_keys
from .engine import discover_engine, engine_capture
from .options import ConnectOptions

MCP_REMOTE_VERSION = "0.16.6"


def cmd_connect(configuration: Configuration, args: ConnectOptions) -> int:
    """Print connection instructions."""
    deployment = deployment_from_dir(args.dir)
    d = deployment.path
    env = read_env(deployment)
    keys = read_keys(deployment)
    name = args.key or ("admin" if "admin" in keys else next(iter(sorted(keys)), None))
    if name not in keys:
        raise CliError("no such API key; see `sandboxctl key DIR list`")
    key = keys[name].value if args.show else "$SANDBOX_API_KEY"
    port = env.get("HTTPS_PORT", "443")
    base = f"https://{env.get('SANDBOX_DOMAIN', 'localhost')}" + ("" if port == "443" else f":{port}")
    label = env.get("SANDBOX_NAME", "sandbox")
    if not args.show:
        out(f"export SANDBOX_API_KEY=...   # the key '{name}': sandboxctl key {shlex.quote(args.dir)} list --show\n")
    out("Claude Code:")
    out(f'  claude mcp add --transport http {label} {base}/mcp --header "Authorization: Bearer {key}"\n')
    out("Codex (reads the key from the environment):")
    out(f"  codex mcp add {label} --url {base}/mcp --bearer-token-env-var SANDBOX_API_KEY")
    out(
        f"  for `codex exec` (nobody there to approve each call) add to ~/.codex/config.toml, under [mcp_servers.{label}]:\n"
        '    default_tools_approval_mode = "approve"\n'
    )
    out(
        "Any MCP client: Streamable HTTP at "
        + base
        + "/mcp, header `Authorization: Bearer <key>` or `X-API-Key: <key>`.\n"
    )
    server_env = {"SANDBOX_AUTH": f"Bearer {keys[name].value if args.show else '<key>'}"}
    server = {
        "command": shutil.which("npx") or "npx",
        "args": ["-y", f"mcp-remote@{MCP_REMOTE_VERSION}", f"{base}/mcp", "--header", "Authorization:${SANDBOX_AUTH}"],
        "env": server_env,
    }
    if env.get("USE_LOCAL_CA") == "1":
        server_env["NODE_EXTRA_CA_CERTS"] = str(d / "local-ca.pem")
    out("Claude Desktop (needs Node.js): Settings > Developer > Edit Config, then in claude_desktop_config.json")
    out('  (macOS: ~/Library/Application Support/Claude/) add under "mcpServers", and restart the app:')
    out("  " + json.dumps({label: server}, indent=2).replace("\n", "\n  ") + "\n")
    out("Files (screen recordings, models, renders):")
    out(f'  curl -H "Authorization: Bearer {key}" {base}/files/home/Videos/pcctl/            # list')
    out(f'  curl -H "Authorization: Bearer {key}" -O {base}/files/home/work/model.stl          # download')
    out(f'  curl -H "Authorization: Bearer {key}" -T local.blend {base}/files/home/work/local.blend   # upload\n')
    out("What happened in it, from the monitor (a copy the agents cannot alter):")
    out(f'  curl -H "Authorization: Bearer {key}" "{base}/monitor/status"')
    out(
        f'  curl -H "Authorization: Bearer {key}" "{base}/monitor/log?since=2h"            # prompts, commands, file changes, desktop'
    )
    out(f'  curl -H "Authorization: Bearer {key}" "{base}/monitor/exec?since=30m&grep=curl"  # every program started')
    out(
        f'  curl -H "Authorization: Bearer {key}" "{base}/monitor/recordings/"               # screen videos; append a path to download'
    )
    out(
        f'  curl -H "Authorization: Bearer {key}" "{base}/monitor/usage?since=2h"          # CPU, memory, GPU, network + agents\' tokens'
    )
    out(
        f'  curl -H "Authorization: Bearer {key}" "{base}/monitor/usage/agents?since=1d"   # tokens and estimated cost per session\n'
    )
    out("A shell inside, in the desktop session:  docker compose exec -it sandbox sandbox-run")
    if env.get("USE_LOCAL_CA") == "1":
        ca = d / "local-ca.pem"
        bundle = d / "local-ca-bundle.pem"
        r = engine_capture(
            discover_engine(configuration), "compose", "exec", "-T", "proxy", "cat", "/etc/local_ca/caCert.pem", cwd=d
        )
        if r.returncode == 0 and "BEGIN CERTIFICATE" in r.stdout:
            write_file(ca, r.stdout)
            system = next(
                (
                    p
                    for p in (
                        "/etc/ssl/certs/ca-certificates.crt",
                        "/etc/pki/tls/certs/ca-bundle.crt",
                        "/etc/ssl/cert.pem",
                    )
                    if Path(p).exists()
                ),
                None,
            )
            if system:
                with Path(system).open(encoding="utf-8") as f:
                    write_file(bundle, f.read().rstrip("\n") + "\n" + r.stdout)
        if ca.exists():
            q, qb = shlex.quote(str(ca)), shlex.quote(str(bundle if bundle.exists() else ca))
            out(
                f"\nThe certificate comes from a local CA, saved in {ca}. Clients must trust it:\n"
                f"  Claude Code:  NODE_EXTRA_CA_CERTS={q} claude ...\n"
                f"  Codex:        SSL_CERT_FILE={qb} codex ...      (system CAs + this one)\n"
                f"  curl:         curl --cacert {q} ..."
            )
        else:
            out(
                "\nThe certificate comes from a local CA, which exists once the proxy has started:\n"
                f"  cd {shlex.quote(str(d))} && docker compose up -d, then run `sandboxctl connect` again "
                "(it saves the CA as local-ca.pem).\n  Meanwhile curl works with -k."
            )
    return 0


def base_url(env: dict[str, str]) -> str:
    """Return the deployment URL."""
    port = env.get("HTTPS_PORT", "443")
    return f"https://{env.get('SANDBOX_DOMAIN', 'localhost')}" + ("" if port == "443" else f":{port}")


def local_ca(configuration: Configuration, d: Path, env: dict[str, str]) -> Path | None:
    """Locate or retrieve the deployment CA certificate."""
    if env.get("USE_LOCAL_CA") != "1":
        return None
    ca = d / "local-ca.pem"
    r = engine_capture(
        discover_engine(configuration), "compose", "exec", "-T", "proxy", "cat", "/etc/local_ca/caCert.pem", cwd=d
    )
    if r.returncode == 0 and "BEGIN CERTIFICATE" in r.stdout:
        write_file(ca, r.stdout)
    return ca if ca.exists() else None
