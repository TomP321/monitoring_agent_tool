"""Account selection and attachment."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from types import MappingProxyType

from .common import CliError, ask, ask_text, interactive, out
from .configuration import Configuration
from .deployment import Deployment, deployment_from_dir, edit_accounts, edit_env, read_env
from .engine import compose
from .lifecycle import show_status, start
from .options import LoginOptions


@dataclass(frozen=True)
class Agent:
    """An agent and its login options."""

    title: str
    sub: str
    api: str
    env: str
    key_var: str
    key_re: str


AGENTS = MappingProxyType(
    {
        "claude": Agent(
            title="Claude Code",
            sub="Claude subscription (Pro/Max/Team)",
            api="Anthropic API key (billed per use)",
            env="CLAUDE_LOGIN",
            key_var="ANTHROPIC_API_KEY",
            key_re=r"sk-ant-[A-Za-z0-9_-]{20,}",
        ),
        "codex": Agent(
            title="Codex",
            sub="ChatGPT subscription (Plus/Pro/Business)",
            api="OpenAI API key (billed per use)",
            env="CODEX_LOGIN",
            key_var="OPENAI_API_KEY",
            key_re=r"sk-[A-Za-z0-9_-]{20,}",
        ),
    }
)


class LoginMethod(str, Enum):
    """Login method values."""

    SUBSCRIPTION = "subscription"
    API_KEY = "api-key"
    NONE = "none"


LOGIN_METHODS = tuple(method.value for method in LoginMethod)


def choose_login(
    configuration: Configuration, deployment: Deployment, agent: str, method: str | None = None, key: str | None = None
) -> str | None:
    """Choose and save an agent login method."""
    a = AGENTS[agent]
    if method is None:
        if not interactive():
            return None
        method = LOGIN_METHODS[
            ask(
                f"\n{a.title}: how does it log in?",
                [a.sub, a.api, "not now (no account for it in this sandbox)"],
            )
        ]
    login = LoginMethod(method)
    acc: dict[str, str] = {}
    pending: str | None = None
    if login is LoginMethod.API_KEY:
        env_key = (configuration.environ.get(a.key_var) or "").strip()
        if not key and env_key:
            key = env_key
            out(f"  {a.key_var}: taken from the environment (.env)")
        if not key:
            if not interactive():
                raise CliError(f"--{agent} api-key: put the key in ${a.key_var} of this shell")
            key = ask_text(f"  {a.key_var} (not shown while typed)", check=a.key_re, secret=True)
        elif not re.fullmatch(a.key_re, key):
            raise CliError(f"{a.key_var} does not look like a key")
        acc[a.key_var] = key
        if agent == "claude":
            acc["CLAUDE_CODE_OAUTH_TOKEN"] = ""
    elif login is LoginMethod.SUBSCRIPTION:
        acc[a.key_var] = ""
        if agent == "claude":
            token = ""
            if interactive():
                out(
                    "  Log in from the browser once the sandbox has started (a link and a code to paste), or paste\n"
                    "  a long-lived token made with `claude setup-token` on a machine where you are logged in."
                )
                token = ask_text(
                    "  token (Enter: log in from the browser)",
                    check=r"sk-ant-oat[A-Za-z0-9_-]{20,}",
                    secret=True,
                    optional=True,
                )
            acc["CLAUDE_CODE_OAUTH_TOKEN"] = token
            pending = None if token else "claude"
        else:
            out(
                "  Codex logs in once the sandbox has started: a link and a one-time code for your browser."
                if interactive()
                else ""
            )
            pending = "codex"
    else:
        acc[a.key_var] = ""
        acc["CLAUDE_CODE_OAUTH_TOKEN" if agent == "claude" else "CODEX_AUTH_JSON"] = ""
    edit_accounts(deployment, acc)
    edit_env(deployment, {a.env: login.value})
    return pending


def do_login(configuration: Configuration, d: Path, agent: str) -> bool:
    """Run the interactive subscription login."""
    a = AGENTS[agent]
    out(f"\n--- {a.title}: log in with your subscription " + "-" * 40)
    if agent == "claude":
        out("Open the link shown below in your browser, approve, then paste the code here.")
        cmd = ["exec", "-it", "-e", "BROWSER=false", "sandbox", "sandbox-run", "claude", "auth", "login", "--claudeai"]
    else:
        out("Open the link shown below in your browser and enter the code.")
        cmd = ["exec", "-it", "sandbox", "sandbox-run", "codex", "login", "--device-auth"]
    rc = compose(configuration, d, *cmd, interactive_io=True)
    out(
        f"{a.title}: "
        + (
            "logged in."
            if rc == 0
            else f"login not completed. Retry with: sandboxctl login {shlex.quote(str(d))} {agent}"
        )
    )
    return rc == 0


def apply_accounts(
    configuration: Configuration, d: Path, pending: list[str], *, codex_key_changed: bool = False
) -> bool:
    """Apply the deployment account settings."""
    if not start(configuration, d):
        return False
    if codex_key_changed:
        r = compose(
            configuration,
            d,
            "exec",
            "-T",
            "sandbox",
            "sh",
            "-c",
            "printenv OPENAI_API_KEY | /opt/codex/codex login --with-api-key >/dev/null 2>&1",
        )
        out("Codex: API key stored." if r.returncode == 0 else "Codex: could not store the API key.")
    for agent in pending:
        do_login(configuration, d, agent)
    show_status(configuration, d)
    return True


def cmd_login(configuration: Configuration, args: LoginOptions) -> int:
    """Dispatch the account login command."""
    deployment = deployment_from_dir(args.dir)
    d = deployment.path
    read_env(deployment)
    if args.status:
        show_status(configuration, d)
        return 0
    agents = [args.agent] if args.agent else ["claude", "codex"]
    if not args.method and not interactive():
        raise CliError("give --method subscription|api-key|none (or run it in a terminal to be asked)")
    pending = [p for p in (choose_login(configuration, deployment, ag, args.method) for ag in agents) if p]
    apply_accounts(
        configuration,
        d,
        pending,
        codex_key_changed="codex" in agents and read_env(deployment).get("CODEX_LOGIN") == "api-key",
    )
    return 0
