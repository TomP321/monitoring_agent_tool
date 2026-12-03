from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import urllib.request
from pathlib import Path

from .common import out, run
from .manifest import load_manifest, manifest_path
from .options import SnapshotOptions


def _first(cmd: list[str], pattern: str) -> str | None:
    try:
        r = run(cmd, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(pattern, r.stdout + r.stderr)
    return m.group(1) if m else None


def _flatpak_version(app: str) -> str | None:
    return _first(["flatpak", "info", app], r"Version:\s*(\S+)") if shutil.which("flatpak") else None


def _fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "sandboxctl"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return bytes(r.read()).decode("utf-8", "replace")


def _blender_release(series: str) -> tuple[str | None, str | None]:
    """Newest patch release of a Blender series and the checksum of its Linux archive, from blender.org."""
    listing = _fetch(f"https://download.blender.org/release/Blender{series}/")
    patches = sorted({int(p) for p in re.findall(rf"blender-{re.escape(series)}\.(\d+)-linux-x64\.tar\.xz", listing)})
    if not patches:
        return None, None
    version = f"{series}.{patches[-1]}"
    sums = _fetch(f"https://download.blender.org/release/Blender{series}/blender-{version}.sha256")
    m = re.search(rf"([0-9a-f]{{64}})\s+blender-{re.escape(version)}-linux-x64\.tar\.xz", sums)
    return version, m.group(1) if m else None


def identity() -> list[str]:
    """Strings that identify whoever builds the image: none of them may be found inside it."""
    found = set()
    import pwd

    try:
        pw = pwd.getpwuid(os.getuid())
        found.add(pw.pw_name)
        gecos = pw.pw_gecos.split(",")[0].strip()
        if len(gecos) >= 4:
            found.add(gecos)
    except KeyError:
        pass
    host = socket.gethostname()
    if host and host not in ("localhost", "buildkitsandbox"):
        found.add(host)
    for key in ("user.email", "user.name"):
        r = run(["git", "config", "--global", key]) if shutil.which("git") else None
        if r and r.stdout.strip():
            found.add(r.stdout.strip())
    generic = ("root", "agent", "user", "ubuntu", "runner", "runneradmin", "admin", "docker", "build", "builder")
    return sorted(s for s in found if len(s) >= 4 and s not in generic)  # an account every machine has names nobody


def cmd_snapshot(args: SnapshotOptions) -> int:
    manifest = manifest_path()
    doc = load_manifest()
    seen: dict[str, str | None] = {}
    try:
        with Path("/etc/os-release").open(encoding="utf-8") as f:
            rel = dict(line.rstrip("\n").split("=", 1) for line in f if "=" in line)
        if rel.get("ID") == "ubuntu":
            seen["ubuntu"] = rel.get("VERSION_ID", "").strip('"')
    except OSError:
        pass
    seen["claude_code"] = _first(["claude", "--version"], r"(\d+\.\d+\.\d+)")
    seen["codex"] = _first(["codex", "--version"], r"(\d+\.\d+\.\d+)")
    blender = _flatpak_version("org.blender.Blender") or _first(
        ["blender", "--version"], r"Blender (\d+\.\d+(?:\.\d+)?)"
    )
    if blender:
        series = ".".join(blender.split(".")[:2])
        try:
            version, digest = _blender_release(series)
        except OSError as e:
            out(f"  blender.org not reachable ({e}): keeping Blender {doc['blender']}")
            version = digest = None
        if version and digest:
            seen["blender"], seen["blender_sha256"] = version, digest
    seen["cuda"] = _first(["nvidia-smi"], r"CUDA Version:\s*(\d+\.\d+)") if shutil.which("nvidia-smi") else None
    seen["freecad"] = _flatpak_version("org.freecad.FreeCAD") or _first(["freecad", "--version"], r"(\d+\.\d+\.\d+)")
    out("This machine -> the image")
    for key, label in (
        ("ubuntu", "Ubuntu"),
        ("claude_code", "Claude Code"),
        ("codex", "Codex"),
        ("blender", "Blender"),
        ("freecad", "FreeCAD"),
        ("cuda", "CUDA (driver)"),
    ):
        new = seen.get(key)
        if new and new != doc.get(key):
            out(f"  {label:12} {doc.get(key)} -> {new}")
            doc[key] = new
            if key == "blender":
                doc["blender_sha256"] = seen["blender_sha256"]
        else:
            out(f"  {label:12} {doc.get(key)}" + ("" if new else "   (not found here: manifest value kept)"))
    if not args.dry_run:
        with manifest.open("w", encoding="utf-8") as f:
            json.dump(doc, f, indent=2)
            f.write("\n")
        out(f"  written to {os.path.relpath(manifest)}")

    out("\nOn this machine, and NOT in the image (nothing is copied from the disk):")
    home = Path.home()
    stores = [
        ("Claude login", ".claude/.credentials.json"),
        ("Codex / ChatGPT login", ".codex/auth.json"),
        ("GitHub CLI login", ".config/gh/hosts.yml"),
        ("SSH keys", ".ssh"),
        ("GNOME keyring", ".local/share/keyrings"),
        ("online accounts", ".config/goa-1.0"),
        ("git credentials", ".git-credentials"),
        ("Chrome profile", ".config/google-chrome"),
        ("Firefox profile (snap)", "snap/firefox/common/.mozilla"),
        ("Firefox profile", ".mozilla"),
        ("Brave profile", ".config/BraveSoftware"),
        ("Edge profile", ".config/microsoft-edge"),
        ("Discord", ".config/discord"),
        ("Steam", ".steam"),
        ("Steam library", ".local/share/Steam"),
    ]
    for label, rel_path in stores:
        if (home / rel_path).exists():
            out(f"  - {label}: ~/{rel_path}")
    apps = set()
    for folder in (
        home / ".local/share/applications",
        "/usr/share/applications",
        "/var/lib/flatpak/exports/share/applications",
        home / ".local/share/flatpak/exports/share/applications",
        "/var/lib/snapd/desktop/applications",
    ):
        try:
            names = list(Path(folder).iterdir())
        except OSError:
            continue
        for name in names:
            if not name.name.endswith(".desktop"):
                continue
            try:
                with name.open(encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError:
                continue
            if re.search(r"^NoDisplay=true", text, re.M):
                continue
            m = re.search(r"^Name=(.+)$", text, re.M)
            if m:
                apps.add(m.group(1).strip())
    carried = (
        "blender",
        "freecad",
        "firefox",
        "files",
        "text editor",
        "ptyxis",
        "terminal",
        "openscad",
        "image viewer",
        "settings",
        "agenti",
    )
    left = sorted(a for a in apps if not any(c in a.lower() for c in carried))
    out(
        f"  - {len(left)} applications of this desktop, e.g. "
        + ", ".join(left[:14])
        + (" ..." if len(left) > 14 else "")
    )
    out(
        "  The image holds: GNOME Shell (headless), pcctl, Claude Code, Codex, Blender, FreeCAD, OpenSCAD, f3d,\n"
        "  Firefox, a terminal, a file manager, a text editor and developer tools. See sandbox/Dockerfile."
    )
    return 0
