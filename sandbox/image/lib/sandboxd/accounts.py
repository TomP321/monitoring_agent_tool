"""Attach the Claude and OpenAI accounts given to this sandbox, and set the agents up to work unattended.

No account lives in the image: credentials arrive when the container is created, as environment variables or
as files in /run/secrets, and what the agents then store (tokens, sessions) stays in the home volume.

    Claude Code   CLAUDE_CODE_OAUTH_TOKEN   a subscription: the token printed by `claude setup-token`
                  ANTHROPIC_API_KEY         an API key (billed per use)
    Codex         OPENAI_API_KEY            an API key
                  CODEX_AUTH_JSON           a ChatGPT login: the content of ~/.codex/auth.json, plain or base64

Each of them may also be a file /run/secrets/<name in lower case>. Nothing given: log in by hand once, the
home volume remembers it:  docker exec -it <container> claude   (then /login)
                           docker exec -it <container> codex login --device-auth

SANDBOX_AUTONOMOUS=1 lets both agents act without asking for permission (the container is the boundary).

Models: Claude Code runs claude-opus-5-5 and Codex gpt-6.2-sol, each at its model's default effort, set again
at every start. SANDBOX_CLAUDE_MODEL / SANDBOX_CODEX_MODEL choose others ("" leaves the agent's own choice);
SANDBOX_CLAUDE_EFFORT / SANDBOX_CODEX_EFFORT set an effort instead of the default.

Usage: sandbox-accounts [apply|status]. `apply` writes the environment for the session, one KEY=VALUE per
line, to the file named by SANDBOX_ENV_OUT (that is how sandbox-session takes it); nothing secret on stdout.
"""

import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .accounts_config import Config as Config
from .common import Document, atomic_json

BEGIN, END = "<!-- sandbox:begin -->", "<!-- sandbox:end -->"


def say(msg: str) -> None:
    print(f"accounts: {msg}", flush=True)


def load_json(path: Path) -> Document | None:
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
    (path.parent).mkdir(exist_ok=True, parents=True)
    atomic_json(path, doc, indent=2, ascii=False, newline=True, mode=mode)


def _set_top_level(text: str, key: str, value: str) -> str:
    """`key = value` among the top-level keys of a TOML text (before the first table)."""
    line = f"{key} = {value}"
    head, sep, tail = text, "", ""
    m = re.search(r"^\[", text, re.M)
    if m:
        head, tail = text[: m.start()], text[m.start() :]
    pat = re.compile(rf"^{re.escape(key)}\s*=.*$", re.M)
    head = pat.sub(line, head, count=1) if pat.search(head) else line + "\n" + head
    return head + sep + tail


def _drop_top_level(text: str, key: str) -> str:
    m = re.search(r"^\[", text, re.M)
    head, tail = (text[: m.start()], text[m.start() :]) if m else (text, "")
    return re.sub(rf"^{re.escape(key)}\s*=.*\n?", "", head, flags=re.M) + tail


class Accounts:
    def __init__(self, config: Config) -> None:
        self.config = config

    def secret(self, name: str) -> str | None:
        """A credential from /run/secrets/<name> or from the environment, stripped; None when absent."""
        for path in (self.config.secrets_dir / name.lower(), self.config.secrets_dir / name):
            try:
                with path.open(encoding="utf-8") as f:
                    value = f.read().strip()
                if value:
                    return value
            except OSError:
                pass
        return self.config.secrets.get(name)

    def autonomous(self) -> bool:
        return self.config.autonomous

    def claude(self, env: dict[str, str]) -> None:
        token, key = self.secret("CLAUDE_CODE_OAUTH_TOKEN"), self.secret("ANTHROPIC_API_KEY")
        doc = load_json(self.config.claude_json)
        if doc is not None:
            before = json.dumps(doc, sort_keys=True)
            doc["hasCompletedOnboarding"] = True  # nobody is there to pick a theme
            doc.setdefault("projects", {}).setdefault(str(self.config.work), {})["hasTrustDialogAccepted"] = True
            doc["projects"].setdefault(str(self.config.home), {})["hasTrustDialogAccepted"] = True
            if key and not token:  # an interactive session asks whether to use the key
                approved = doc.setdefault("customApiKeyResponses", {}).setdefault("approved", [])
                if key[-20:] not in approved:
                    approved.append(key[-20:])
            if json.dumps(doc, sort_keys=True) != before:
                save_json(self.config.claude_json, doc)
        settings = load_json(self.config.claude_settings)
        if settings is not None:
            before = json.dumps(settings, sort_keys=True)
            perms = settings.setdefault("permissions", {})
            if self.autonomous():
                perms["defaultMode"] = "bypassPermissions"
                settings["skipDangerousModePermissionPrompt"] = True
            elif perms.get("defaultMode") == "bypassPermissions" and settings.get("_sandbox_autonomous"):
                perms.pop("defaultMode")
                settings.pop("skipDangerousModePermissionPrompt", None)
            settings["_sandbox_autonomous"] = self.autonomous()
            # the status line records the subscription limits (5-hour and weekly windows) for the monitor
            settings["statusLine"] = {"type": "command", "command": "/usr/local/bin/sandbox-limits statusline"}
            if self.config.claude_model:
                settings["model"] = self.config.claude_model
            if self.config.claude_effort:
                settings["effortLevel"] = self.config.claude_effort
            else:
                settings.pop("effortLevel", None)  # the model's default effort
            if json.dumps(settings, sort_keys=True) != before:
                save_json(self.config.claude_settings, settings, 0o644)
        if token:
            env["CLAUDE_CODE_OAUTH_TOKEN"] = token
            say("Claude Code: subscription token attached")
        elif key:
            env["ANTHROPIC_API_KEY"] = key
            say("Claude Code: API key attached")
        elif (self.config.claude_dir / ".credentials.json").exists():
            say("Claude Code: using the login stored in the home volume")
        else:
            say(
                "Claude Code: no account attached (give CLAUDE_CODE_OAUTH_TOKEN or ANTHROPIC_API_KEY, or run "
                "`claude` in the container and type /login)"
            )

    def codex(self, env: dict[str, str]) -> None:
        self.config.codex_dir.mkdir(mode=0o700, exist_ok=True, parents=True)
        key, auth = self.secret("OPENAI_API_KEY"), self.secret("CODEX_AUTH_JSON")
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
        if auth and not self.config.codex_auth.exists():
            # Only the first time: Codex renews this login and the renewed one, in the home volume, is the good one.
            fd = os.open(self.config.codex_auth, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(auth)
            say("Codex: ChatGPT login attached")
        elif key:
            env["OPENAI_API_KEY"] = key
            current = load_json(self.config.codex_auth) or {}
            if current.get("OPENAI_API_KEY") != key and not current.get("tokens"):
                try:
                    r = subprocess.run(
                        [self.config.codex_bin, "login", "--with-api-key"],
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
        elif self.config.codex_auth.exists():
            say("Codex: using the login stored in the home volume")
        else:
            say(
                "Codex: no account attached (give OPENAI_API_KEY or CODEX_AUTH_JSON, or run "
                "`codex login --device-auth` in the container)"
            )
        try:
            with self.config.codex_toml.open(encoding="utf-8") as f:
                text = f.read()
        except FileNotFoundError:
            text = ""
        new = text
        if self.autonomous():
            new = _set_top_level(new, "approval_policy", '"never"')
            new = _set_top_level(new, "sandbox_mode", '"danger-full-access"')
        elif "# sandbox: autonomous" in text:
            new = _drop_top_level(_drop_top_level(new, "approval_policy"), "sandbox_mode")
            new = new.replace("# sandbox: autonomous\n", "")
        if self.config.codex_model:
            new = _set_top_level(new, "model", json.dumps(self.config.codex_model))
        if self.config.codex_effort:
            new = _set_top_level(new, "model_reasoning_effort", json.dumps(self.config.codex_effort))
        else:
            new = _drop_top_level(new, "model_reasoning_effort")  # the model's default effort
        if self.autonomous() and "# sandbox: autonomous" not in new:
            new = "# sandbox: autonomous\n" + new
        if new != text:
            try:
                import tomllib

                tomllib.loads(new)
            except Exception as e:
                say(f"Codex: config.toml not changed ({e})")
            else:
                fd = os.open(
                    self.config.codex_toml.with_name(self.config.codex_toml.name + ".tmp"),
                    os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                    0o600,
                )
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(new)
                Path(self.config.codex_toml.with_name(self.config.codex_toml.name + ".tmp")).replace(
                    self.config.codex_toml
                )

    def notes(self) -> None:
        """What an agent should know about this machine, in the instruction files both agents read."""
        try:
            with self.config.notes.open(encoding="utf-8") as f:
                body = f.read().strip()
        except OSError:
            return
        block = f"{BEGIN}\n{body}\n{END}\n"
        for path in (self.config.claude_dir / "CLAUDE.md", self.config.codex_dir / "AGENTS.md"):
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

    def status(self) -> int:
        print(
            "Claude Code:",
            "token in the environment"
            if self.secret("CLAUDE_CODE_OAUTH_TOKEN")
            else "API key in the environment"
            if self.secret("ANTHROPIC_API_KEY")
            else "login stored in the home"
            if (self.config.claude_dir / ".credentials.json").exists()
            else "no account",
        )
        r = subprocess.run([self.config.codex_bin, "login", "status"], capture_output=True, text=True, timeout=30)
        print(
            "Codex:", (r.stdout or r.stderr).strip().splitlines()[-1] if (r.stdout or r.stderr).strip() else "unknown"
        )
        print("Unattended (no permission prompts):", "yes" if self.autonomous() else "no")
        print(
            "Models:",
            f"Claude Code {self.config.claude_model or 'its own choice'} ({self.config.claude_effort or 'default effort'}),",
            f"Codex {self.config.codex_model or 'its own choice'} ({self.config.codex_effort or 'default effort'})",
        )
        return 0

    def main(self, argv: list[str]) -> int:
        if argv[:1] == ["status"]:
            return self.status()
        self.config.work.mkdir(exist_ok=True, parents=True)
        env: dict[str, str] = {}
        for step in (self.claude, self.codex):
            try:
                step(env)
            except Exception as e:  # a problem with one account must not keep the desktop from starting
                say(f"{step.__name__}: {type(e).__name__}: {e}")
        try:
            self.notes()
        except Exception as e:
            say(f"notes: {type(e).__name__}: {e}")
        if self.autonomous():
            env["IS_SANDBOX"] = "1"
            say("agents act without asking for permission (SANDBOX_AUTONOMOUS=1)")
        out = self.config.env_out
        if out:
            fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                for k, v in env.items():
                    f.write(f"{k}={v}\n")
        return 0


def main(argv: list[str] | None = None) -> int:
    return Accounts(Config.from_env()).main(sys.argv[1:] if argv is None else argv)
