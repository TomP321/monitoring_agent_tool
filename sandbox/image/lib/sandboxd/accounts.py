"""Account selection and attachment."""

import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .common import Document, atomic_json
from .configuration import AccountsConfig as Config

BEGIN, END = "<!-- sandbox:begin -->", "<!-- sandbox:end -->"


def say(msg: str) -> None:
    """Write a service log message."""
    print(f"accounts: {msg}", flush=True)


def load_json(path: Path) -> Document | None:
    """Read a JSON document if present."""
    try:
        with path.open(encoding="utf-8") as f:
            doc = json.load(f)
        return doc if isinstance(doc, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        say(f"{path} is not readable JSON ({e}): left untouched")
        return None


def save_json(path: Path, doc: Document, mode: int = 0o600) -> None:
    """Write a JSON document with the specified mode."""
    (path.parent).mkdir(exist_ok=True, parents=True)
    atomic_json(path, doc, indent=2, ascii=False, newline=True, mode=mode)


def set_top_level(text: str, key: str, value: str) -> str:
    """Set a top-level TOML key."""
    line = f"{key} = {value}"
    head, sep, tail = text, "", ""
    m = re.search(r"^\[", text, re.M)
    if m:
        head, tail = text[: m.start()], text[m.start() :]
    pat = re.compile(rf"^{re.escape(key)}\s*=.*$", re.M)
    head = pat.sub(line, head, count=1) if pat.search(head) else line + "\n" + head
    return head + sep + tail


def drop_top_level(text: str, key: str) -> str:
    """Remove a top-level TOML key."""
    m = re.search(r"^\[", text, re.M)
    head, tail = (text[: m.start()], text[m.start() :]) if m else (text, "")
    return re.sub(rf"^{re.escape(key)}\s*=.*\n?", "", head, flags=re.M) + tail


def secret(config: Config, name: str) -> str | None:
    """Read a configured credential."""
    for path in (config.secrets_dir / name.lower(), config.secrets_dir / name):
        try:
            with path.open(encoding="utf-8") as f:
                value = f.read().strip()
            if value:
                return value
        except OSError:
            pass
    return config.secrets.get(name)


def autonomous(config: Config) -> bool:
    """Return the configured unattended mode."""
    return config.autonomous


def claude(config: Config, env: dict[str, str]) -> None:
    """Apply Claude Code account settings."""
    token, key = secret(config, "CLAUDE_CODE_OAUTH_TOKEN"), secret(config, "ANTHROPIC_API_KEY")
    doc = load_json(config.claude_json)
    if doc is not None:
        before = json.dumps(doc, sort_keys=True)
        doc["hasCompletedOnboarding"] = True
        doc.setdefault("projects", {}).setdefault(str(config.work), {})["hasTrustDialogAccepted"] = True
        doc["projects"].setdefault(str(config.home), {})["hasTrustDialogAccepted"] = True
        if key and not token:
            approved = doc.setdefault("customApiKeyResponses", {}).setdefault("approved", [])
            if key[-20:] not in approved:
                approved.append(key[-20:])
        if json.dumps(doc, sort_keys=True) != before:
            save_json(config.claude_json, doc)
    settings = load_json(config.claude_settings)
    if settings is not None:
        before = json.dumps(settings, sort_keys=True)
        perms = settings.setdefault("permissions", {})
        if autonomous(config):
            perms["defaultMode"] = "bypassPermissions"
            settings["skipDangerousModePermissionPrompt"] = True
        elif perms.get("defaultMode") == "bypassPermissions" and settings.get("_sandbox_autonomous"):
            perms.pop("defaultMode")
            settings.pop("skipDangerousModePermissionPrompt", None)
        settings["_sandbox_autonomous"] = autonomous(config)
        settings["statusLine"] = {"type": "command", "command": "/usr/local/bin/sandbox-limits statusline"}
        if config.claude_model:
            settings["model"] = config.claude_model
        if config.claude_effort:
            settings["effortLevel"] = config.claude_effort
        else:
            settings.pop("effortLevel", None)
        if json.dumps(settings, sort_keys=True) != before:
            save_json(config.claude_settings, settings, 0o644)
    if token:
        env["CLAUDE_CODE_OAUTH_TOKEN"] = token
        say("Claude Code: subscription token attached")
    elif key:
        env["ANTHROPIC_API_KEY"] = key
        say("Claude Code: API key attached")
    elif (config.claude_dir / ".credentials.json").exists():
        say("Claude Code: using the login stored in the home volume")
    else:
        say(
            "Claude Code: no account attached (give CLAUDE_CODE_OAUTH_TOKEN or ANTHROPIC_API_KEY, or run "
            "`claude` in the container and type /login)"
        )


def codex(config: Config, env: dict[str, str]) -> None:
    """Apply Codex account settings."""
    config.codex_dir.mkdir(mode=0o700, exist_ok=True, parents=True)
    key, auth = secret(config, "OPENAI_API_KEY"), secret(config, "CODEX_AUTH_JSON")
    if auth:
        if not auth.lstrip().startswith("{"):
            try:
                auth = base64.b64decode(auth, validate=True).decode()
            except ValueError:
                say("Codex: CODEX_AUTH_JSON is neither JSON nor base64: ignored")
                auth = None
        if auth:
            try:
                json.loads(auth)
            except ValueError:
                say("Codex: CODEX_AUTH_JSON does not hold valid JSON: ignored")
                auth = None
    if auth and not config.codex_auth.exists():
        fd = os.open(config.codex_auth, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(auth)
        say("Codex: ChatGPT login attached")
    elif key:
        env["OPENAI_API_KEY"] = key
        current = load_json(config.codex_auth) or {}
        if current.get("OPENAI_API_KEY") != key and not current.get("tokens"):
            try:
                r = subprocess.run(
                    [config.codex_bin, "login", "--with-api-key"],
                    input=key + "\n",
                    text=True,
                    capture_output=True,
                    timeout=60,
                )
                say(
                    "Codex: API key attached"
                    if r.returncode == 0
                    else f"Codex: could not store the API key ({(r.stderr or r.stdout).strip()[-200:]})"
                )
            except (OSError, subprocess.SubprocessError) as e:
                say(f"Codex: could not store the API key ({e})")
        else:
            say("Codex: API key attached")
    elif config.codex_auth.exists():
        say("Codex: using the login stored in the home volume")
    else:
        say(
            "Codex: no account attached (give OPENAI_API_KEY or CODEX_AUTH_JSON, or run "
            "`codex login --device-auth` in the container)"
        )
    try:
        with config.codex_toml.open(encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        text = ""
    new = text
    if autonomous(config):
        new = set_top_level(new, "approval_policy", '"never"')
        new = set_top_level(new, "sandbox_mode", '"danger-full-access"')
    elif "# sandbox: autonomous" in text:
        new = drop_top_level(drop_top_level(new, "approval_policy"), "sandbox_mode")
        new = new.replace("# sandbox: autonomous\n", "")
    if config.codex_model:
        new = set_top_level(new, "model", json.dumps(config.codex_model))
    if config.codex_effort:
        new = set_top_level(new, "model_reasoning_effort", json.dumps(config.codex_effort))
    else:
        new = drop_top_level(new, "model_reasoning_effort")
    if autonomous(config) and "# sandbox: autonomous" not in new:
        new = "# sandbox: autonomous\n" + new
    if new != text:
        try:
            import tomllib

            tomllib.loads(new)
        except Exception as e:
            say(f"Codex: config.toml not changed ({e})")
        else:
            fd = os.open(
                config.codex_toml.with_name(config.codex_toml.name + ".tmp"),
                os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                0o600,
            )
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(new)
            Path(config.codex_toml.with_name(config.codex_toml.name + ".tmp")).replace(config.codex_toml)


def notes(config: Config) -> None:
    """Install the agent notes."""
    try:
        with config.notes.open(encoding="utf-8") as f:
            body = f.read().strip()
    except OSError:
        return
    block = f"{BEGIN}\n{body}\n{END}\n"
    for path in (config.claude_dir / "CLAUDE.md", config.codex_dir / "AGENTS.md"):
        try:
            with path.open(encoding="utf-8") as f:
                text = f.read()
        except FileNotFoundError:
            text = ""
        if BEGIN in text and END in text:
            new = re.sub(re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n?", block, text, flags=re.S)
        else:
            new = block + ("\n" + text if text.strip() else "")
        if new != text:
            (path.parent).mkdir(exist_ok=True, parents=True)
            with path.open("w", encoding="utf-8") as f:
                f.write(new)


def status(config: Config) -> int:
    """Print the attached account status."""
    print(
        "Claude Code:",
        "token in the environment"
        if secret(config, "CLAUDE_CODE_OAUTH_TOKEN")
        else "API key in the environment"
        if secret(config, "ANTHROPIC_API_KEY")
        else "login stored in the home"
        if (config.claude_dir / ".credentials.json").exists()
        else "no account",
    )
    r = subprocess.run([config.codex_bin, "login", "status"], capture_output=True, text=True, timeout=30)
    print("Codex:", (r.stdout or r.stderr).strip().splitlines()[-1] if (r.stdout or r.stderr).strip() else "unknown")
    print("Unattended (no permission prompts):", "yes" if autonomous(config) else "no")
    print(
        "Models:",
        f"Claude Code {config.claude_model or 'its own choice'} ({config.claude_effort or 'default effort'}),",
        f"Codex {config.codex_model or 'its own choice'} ({config.codex_effort or 'default effort'})",
    )
    return 0


def serve(config: Config, argv: list[str]) -> int:
    """Run the service with the supplied state."""
    if argv[:1] == ["status"]:
        return status(config)
    config.work.mkdir(exist_ok=True, parents=True)
    env: dict[str, str] = {}
    for step in (claude, codex):
        try:
            step(config, env)
        except Exception as e:  # a problem with one account must not keep the desktop from starting
            say(f"{step.__name__}: {type(e).__name__}: {e}")
    try:
        notes(config)
    except Exception as e:
        say(f"notes: {type(e).__name__}: {e}")
    if autonomous(config):
        env["IS_SANDBOX"] = "1"
        say("agents act without asking for permission (SANDBOX_AUTONOMOUS=1)")
    out = config.env_out
    if out:
        fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for k, v in env.items():
                f.write(f"{k}={v}\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the command."""
    return serve(Config.from_env(), sys.argv[1:] if argv is None else argv)
