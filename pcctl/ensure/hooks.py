"""Merge and remove managed JSON hooks and Markdown notes."""

import json
import re
from collections.abc import Callable, Mapping
from pathlib import Path

from .configuration import EnsureConfiguration
from .files import read_text, write_text
from .report import Report, change, ok, problem
from .templates import HOOKS, MD_BEGIN, MD_END, NOTE, Wire


def hook_command(settings: EnsureConfiguration, arg: str) -> str:
    """Render an existing hook command."""
    return f"{settings.base.bin!s} hook {arg}"


def merge_hooks(settings: EnsureConfiguration, doc: Wire, wanted: Mapping[str, tuple[str, int]] | None = None) -> bool:
    """Insert/refresh our hooks inside a Claude/Codex style hooks mapping. Returns True if changed."""
    wanted = HOOKS if wanted is None else wanted
    hooks = doc.get("hooks")
    if not isinstance(hooks, dict):
        hooks = {}
    changed = False
    for event, (arg, timeout) in wanted.items():
        want = {"type": "command", "command": hook_command(settings, arg), "timeout": timeout}
        groups = hooks.get(event)
        if not isinstance(groups, list):
            groups = []
        found = False
        for g in list(groups):
            inner = g.get("hooks") if isinstance(g, dict) else None
            if not isinstance(inner, list):
                continue
            for i, h in enumerate(list(inner)):
                if (
                    isinstance(h, dict)
                    and "pcctl" in str(h.get("command", ""))
                    and " hook " in str(h.get("command", ""))
                ):
                    if found:  # duplicate of ours: drop it
                        inner.remove(h)
                        changed = True
                    elif h != want:
                        inner[i] = want
                        found = changed = True
                    else:
                        found = True
            if not inner:
                groups.remove(g)
                changed = True
        if not found:
            groups.append({"hooks": [want]})
            changed = True
        hooks[event] = groups
    if changed or doc.get("hooks") is not hooks:
        doc["hooks"] = hooks
    return changed


def ensure_note(path: Path, rep: Report, label: str) -> None:
    """Insert or refresh the managed note."""
    text = read_text(path)
    if text is None:
        new = NOTE + "\n"
    elif MD_BEGIN in text and MD_END in text:
        new = re.sub(re.escape(MD_BEGIN) + r".*?" + re.escape(MD_END), lambda unused_match: NOTE, text, flags=re.S)
    else:
        new = text.rstrip("\n") + ("\n\n" if text.strip() else "") + NOTE + "\n"
    if new == text:
        ok(rep, f"{label}: note present")
        return
    change(rep, f"{label}: note written to {path}")
    if not rep.check:
        write_text(path, new)


def ours(hook: object) -> bool:
    """Recognize hooks previously managed by pcctl."""
    return (
        isinstance(hook, dict) and "pcctl" in str(hook.get("command", "")) and " hook " in str(hook.get("command", ""))
    )


def drop_hooks(doc: Wire) -> bool:
    """Take our hooks out of a Claude/Codex style hooks mapping, leaving everybody else's. True if any was there."""
    hooks = doc.get("hooks")
    if not isinstance(hooks, dict):
        return False
    changed = False
    for event, groups in list(hooks.items()):
        if not isinstance(groups, list):
            continue
        for g in list(groups):
            inner = g.get("hooks") if isinstance(g, dict) else None
            if not isinstance(inner, list) or not any(ours(h) for h in inner):
                continue
            changed = True
            g["hooks"] = [h for h in inner if not ours(h)]
            if not g["hooks"]:
                groups.remove(g)
        if not groups:
            del hooks[event]
    if changed and not hooks:
        del doc["hooks"]
    return changed


def drop_json(path: Path, rep: Report, label: str, edit: Callable[[Wire], bool]) -> None:
    """Apply `edit(doc) -> changed` to a JSON file; a file that is not valid JSON is left alone."""
    raw = read_text(path)
    if not raw or not raw.strip():
        return
    try:
        doc = json.loads(raw)
        if not isinstance(doc, dict):
            raise ValueError("not an object")
    except ValueError as e:
        problem(rep, f"{label}: {path} is not valid JSON ({e}); left untouched")
        return
    if edit(doc):
        change(rep, f"{label}: pcctl entries removed from {path}")
        if not rep.check:
            write_text(path, json.dumps(doc, indent=2, ensure_ascii=False) + "\n")


def drop_note(path: Path, rep: Report, label: str) -> None:
    """Remove only the managed note."""
    text = read_text(path)
    if text and MD_BEGIN in text and MD_END in text:
        change(rep, f"{label}: note removed from {path}")
        if not rep.check:
            new = re.sub(r"\n*" + re.escape(MD_BEGIN) + r".*?" + re.escape(MD_END) + r"\n?", "\n", text, flags=re.S)
            write_text(path, new.lstrip("\n"))
