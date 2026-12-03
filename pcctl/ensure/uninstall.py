"""Remove managed configuration and installation files."""

import re

from .configuration import EnsureConfiguration, load
from .files import read_text, run_process, which, write_text
from .hooks import drop_hooks, drop_json, drop_note
from .report import Report, change
from .templates import SERVER, TOML_BEGIN, TOML_END, Wire


def uninstall(settings: EnsureConfiguration, rep: Report) -> Report:
    """Remove the managed installation entries."""
    units = ("pcctld.service", "pcctl-ensure.path", "pcctl-ensure.timer", "pcctl-ensure.service")
    present = [u for u in units if (settings.systemd_dir / u).exists()]
    if present:
        change(rep, "systemd: daemon, watcher and timer stopped and removed")
        if not rep.check:
            if which(settings, "systemctl"):
                run_process(
                    [
                        "systemctl",
                        "--user",
                        "disable",
                        "--now",
                        "pcctld.service",
                        "pcctl-ensure.path",
                        "pcctl-ensure.timer",
                    ]
                )
            for u in present:
                (settings.systemd_dir / u).unlink()
            if which(settings, "systemctl"):
                run_process(["systemctl", "--user", "daemon-reload"])

    def claude_json(doc: Wire) -> bool:
        servers = doc.get("mcpServers")
        return isinstance(servers, dict) and servers.pop(SERVER, None) is not None

    def claude_settings(doc: Wire) -> bool:
        changed = drop_hooks(doc)
        perms = doc.get("permissions")
        if isinstance(perms, dict) and isinstance(perms.get("allow"), list) and f"mcp__{SERVER}" in perms["allow"]:
            perms["allow"].remove(f"mcp__{SERVER}")
            changed = True
        return changed

    drop_json(settings.claude_json, rep, "Claude Code", claude_json)
    drop_json(settings.claude_settings, rep, "Claude Code", claude_settings)
    drop_note(settings.claude_md, rep, "Claude Code")

    text = read_text(settings.codex_toml)
    if text and TOML_BEGIN in text and TOML_END in text:
        change(rep, f"Codex: MCP server `{SERVER}` removed from {settings.codex_toml}")
        if not rep.check:
            write_text(
                settings.codex_toml,
                re.sub(
                    r"\n?" + re.escape(TOML_BEGIN) + r".*?" + re.escape(TOML_END) + r"\n?", "\n", text, flags=re.S
                ).lstrip("\n"),
            )
    drop_json(settings.codex_hooks, rep, "Codex", drop_hooks)
    drop_note(settings.codex_md, rep, "Codex")

    link = settings.base.home / ".local" / "bin" / "pcctl"
    for label, path in (
        ("panel: launcher", settings.launcher),
        ("extension: link", settings.ext_dir),
        ("command: ~/.local/bin/pcctl", link),
    ):
        if path.is_symlink() or (path).is_file():
            change(rep, f"{label} removed")
            if not rep.check:
                path.unlink()
    return rep


def uninstall_main(*, check: bool = False) -> int:
    """Run uninstall and print the removal report."""
    settings = load()
    rep = uninstall(settings, Report(check=check))
    for kind, what in rep.lines:
        print(f"[{'removed' if kind == 'fixed' else 'would remove' if kind == 'would fix' else kind}] {what}")
    if not rep.changed:
        print("Nothing of pcctl is installed here.")
    root = settings.base.root
    print(
        f"Left in place: the sources ({root}), the settings (~/.config/pcctl) and the journal "
        "(~/.local/state/pcctl). Delete them by hand if you want them gone."
    )
    return 1 if rep.problems else 0
