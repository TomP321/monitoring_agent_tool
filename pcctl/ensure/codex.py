"""Codex configuration merge and validation."""

import contextlib
import json
import re

from .configuration import EnsureConfiguration
from .files import read_text, run_process, which, write_text
from .hooks import ensure_note, merge_hooks
from .report import Report, change, note, ok, problem
from .templates import CODEX_EVENTS, SERVER, TOML_BEGIN, TOML_END, codex_entry


def toml_block(settings: EnsureConfiguration) -> str:
    """Render the managed TOML block."""
    lines = [TOML_BEGIN, f"[mcp_servers.{SERVER}]"]
    for k, v in codex_entry(settings).items():
        lines.append(f"{k} = {json.dumps(v)}")  # JSON strings/arrays/ints are valid TOML here
    lines.append(TOML_END)
    return "\n".join(lines) + "\n"


def strip_table(text: str, name: str) -> str:
    """Remove [name] and [name.*] tables (header up to the next table header) from TOML text."""
    out, skipping = [], False
    head = re.compile(r"^\s*\[\[?\s*([^\]]+?)\s*\]\]?\s*(#.*)?$")
    for line in text.splitlines(keepends=True):
        m = head.match(line)
        if m:
            key = m.group(1).replace('"', "").replace("'", "").replace(" ", "")
            skipping = key == name or key.startswith(name + ".")
        if not skipping:
            out.append(line)
    return "".join(out)


def ensure_codex(settings: EnsureConfiguration, rep: Report) -> None:
    """Merge the existing Codex registration and hooks."""
    import tomllib

    codex = which(settings, "codex")
    if codex is None and not (settings.codex_dir).is_dir():
        note(rep, "Codex: not installed, skipped")
        return
    raw = read_text(settings.codex_toml)
    text = raw or ""
    try:
        cfg = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        problem(rep, f"Codex: {settings.codex_toml} is not valid TOML ({e}); left untouched")
        cfg = None
    if cfg is not None:
        if (cfg.get("mcp_servers") or {}).get(SERVER) == codex_entry(settings):
            ok(rep, "Codex: MCP server `pc` registered")
        else:
            body = re.sub(
                r"\n?" + re.escape(TOML_BEGIN) + r".*?" + re.escape(TOML_END) + r"\n?", "\n", text, flags=re.S
            )
            body = strip_table(body, f"mcp_servers.{SERVER}").rstrip("\n")
            new = (body + "\n\n" if body.strip() else "") + toml_block(settings)
            good = False
            with contextlib.suppress(tomllib.TOMLDecodeError):
                good = (tomllib.loads(new).get("mcp_servers") or {}).get(SERVER) == codex_entry(settings)
            if not good:
                problem(rep, "Codex: could not produce a valid config.toml; left untouched")
            else:
                change(rep, "Codex: MCP server `pc` registered in config.toml")
                if not rep.check:
                    write_text(settings.codex_toml, new, 0o600 if raw is None else None)
                    if codex:  # let Codex itself validate; roll back if it objects
                        code, out = run_process([codex, "mcp", "get", SERVER], timeout=30)
                        if code != 0:
                            if raw is None:
                                settings.codex_toml.unlink()
                            else:
                                write_text(settings.codex_toml, raw)
                            problem(rep, f"Codex rejected the new config, rolled back: {out[-300:]}")
    # hooks.json
    raw = read_text(settings.codex_hooks)
    try:
        doc = json.loads(raw) if raw and raw.strip() else {}
        if not isinstance(doc, dict):
            raise ValueError("not an object")
    except ValueError as e:
        problem(rep, f"Codex: {settings.codex_hooks} is not valid JSON ({e}); left untouched")
        doc = None
    if doc is not None:
        if merge_hooks(settings, doc, CODEX_EVENTS):
            change(
                rep,
                "Codex: hooks.json (performance notes, activity journal, end-of-turn signal for the "
                "band; Codex asks you to trust new hooks once via /hooks)",
            )
            if not rep.check:
                write_text(settings.codex_hooks, json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
        else:
            ok(rep, "Codex: hooks.json")
        # Codex runs a hook only after the user has approved it: say which ones are still waiting.
        waiting = [
            event
            for event in CODEX_EVENTS
            if f"{settings.codex_hooks}:{re.sub(r'(?<!^)(?=[A-Z])', '_', event).lower()}:" not in text
        ]
        if waiting and len(waiting) < len(CODEX_EVENTS):
            note(
                rep,
                f"Codex: the hooks {', '.join(waiting)} wait for your approval (open Codex, type /hooks); "
                "until then Codex activity is recorded when a tool call ends, not while it runs",
            )
        elif waiting:
            note(rep, "Codex: the pcctl hooks wait for your approval (open Codex, type /hooks)")
    ensure_note(settings.codex_md, rep, "Codex")
