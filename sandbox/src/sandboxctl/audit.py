"""Audit a built image."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import cast

from .common import CliError, out
from .configuration import Configuration
from .engine import discover_engine, engine_capture
from .manifest import load_manifest
from .options import AuditOptions
from .snapshot import identity

CREDENTIAL_FILES = (
    ".credentials.json",
    ".claude.json",
    "auth.json",
    "hosts.yml",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
    ".netrc",
    ".git-credentials",
    ".pypirc",
    "login.keyring",
    "user.keystore",
    "cookies.sqlite",
    "logins.json",
    "key4.db",
    "Login Data",
    "Cookies",
    "credentials",
    "credentials.json",
    "token.json",
    ".env",
)


SECRET_ENV = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)", re.I)


AUDIT_SCRIPT = r"""
set -u
echo "== home"
find /home /root -mindepth 2 -maxdepth 4 ! -name .bashrc ! -name .profile ! -name .bash_logout 2>/dev/null | head -50
echo "== credential files"
IFS='
'
for n in $CRED_NAMES; do
    find / \( -path /proc -o -path /sys -o -path /dev -o -path /usr/lib -o -path /usr/share -o -path /usr/include \
        -o -path /opt/blender -o -path /opt/freecad -o -path /opt/conda -o -path "/usr/local/cuda*" -o -path /var/lib/dpkg \) -prune -o -name "$n" -print 2>/dev/null
done | head -50
echo "== private keys"
grep -rIl --exclude-dir=proc --exclude-dir=sys --exclude-dir=dev -e "-----BEGIN [A-Z ]*PRIVATE KEY-----" \
    /home /root /etc /opt/pcctl /opt/claude /opt/codex /usr/local /srv /var/lib /tmp 2>/dev/null \
    | grep -v -e "^/etc/ssl/private/ssl-cert-snakeoil" | head -20
echo "== unwanted names"
for w in $DENY_WORDS; do
    find / \( -path /proc -o -path /sys -o -path /dev \) -prune -o -iname "*$w*" -print 2>/dev/null \
        | grep -v -e "/site-packages/" -e "^/opt/conda/pkgs/" | grep -iE "(^|[^a-z])$w([^a-z]|$)" | head -10
done
echo "== identity"
for w in $IDENTITY; do
    grep -rIlF --exclude-dir=proc --exclude-dir=sys --exclude-dir=dev -e "$w" \
        /home /root /etc /opt/pcctl /usr/local /srv /var/log /tmp 2>/dev/null | head -10 | sed "s|^|$w: |"
    find / \( -path /proc -o -path /sys -o -path /dev \) -prune -o -iname "*$w*" -print 2>/dev/null | head -10 | sed "s|^|$w: |"
done
echo "== end"
"""


def audit(
    configuration: Configuration,
    image: str,
    deny: Sequence[str] = (),
    *,
    quiet: bool = False,
    platform: str | None = None,
) -> int:
    """Inspect an image for prohibited contents."""
    eng = discover_engine(configuration)
    doc = load_manifest()
    words = sorted(set(cast(Sequence[str], doc.get("never_include") or [])) | set(deny))
    ident = identity()
    problems: list[str] = []

    def check(title: str, lines: list[str], hint: str = "") -> None:
        """Record the result of a check."""
        lines = [x for x in lines if x.strip()]
        if lines:
            problems.append(title)
            out(f"  [FAIL] {title}" + (f" ({hint})" if hint else ""))
            for x in lines[:12]:
                out(f"         {x}")
        else:
            out(f"  [ ok ] {title}")

    out(f"Audit of {image}" + (f" ({platform})" if platform else ""))
    plat = ["--platform", platform] if platform else []
    r = engine_capture(eng, "image", "inspect", *plat, image)
    if r.returncode != 0:
        raise CliError(f"no such image: {image}")
    cfg = json.loads(r.stdout)[0].get("Config") or {}
    check(
        "no secret in the image environment",
        [
            e.split("=", 1)[0]
            for e in cfg.get("Env") or []
            if SECRET_ENV.search(e.split("=", 1)[0]) and e.split("=", 1)[1]
        ],
    )
    check("runs as an unprivileged user", [] if cfg.get("User") not in ("", "root", "0", None) else ["User is root"])
    hist = engine_capture(eng, "history", *plat, "--no-trunc", "--format", "{{.CreatedBy}}", image).stdout
    check(
        "no identity of the builder in the image history",
        [f"{w}: found in a build command" for w in ident if w.lower() in hist.lower()],
    )
    r = engine_capture(
        eng,
        "run",
        "--rm",
        *plat,
        "--network",
        "none",
        "--user",
        "root",
        "--entrypoint",
        "/bin/sh",
        "-e",
        "CRED_NAMES=" + "\n".join(CREDENTIAL_FILES),
        "-e",
        "DENY_WORDS=" + "\n".join(words),
        "-e",
        "IDENTITY=" + "\n".join(ident),
        image,
        "-c",
        AUDIT_SCRIPT,
        timeout=900,
    )
    if "== end" not in r.stdout:
        raise CliError(f"could not inspect the image contents: {(r.stderr or r.stdout).strip()[-400:]}")
    sections: dict[str, list[str]] = {}
    name: str | None = None
    for line in r.stdout.splitlines():
        if line.startswith("== "):
            name = line[3:]
            sections[name] = []
        elif name:
            sections[name].append(line)
    check("the home directories are empty", sections.get("home", []), "files baked into a home directory")
    check("no credential file anywhere", sections.get("credential files", []))
    check("no private key", sections.get("private keys", []))
    check(f"none of the unwanted applications ({', '.join(words)})", sections.get("unwanted names", []))
    check(
        f"no trace of the builder's identity ({len(ident)} strings checked: user name, host name, git identity)",
        sections.get("identity", []),
    )
    size = engine_capture(eng, "image", "inspect", *plat, "--format", "{{.Size}}", image).stdout.strip()
    out(
        f"  image size: {int(size) / 1e9:.2f} GB to pull (compressed layers; about four times that unpacked)"
        if size.isdigit()
        else ""
    )
    out("PASSED" if not problems else f"FAILED: {len(problems)} check(s)")
    return 0 if not problems else 1


def cmd_audit(configuration: Configuration, args: AuditOptions) -> int:
    """Run the image audit command."""
    return audit(configuration, args.image, deny=args.deny or (), platform=args.platform)
