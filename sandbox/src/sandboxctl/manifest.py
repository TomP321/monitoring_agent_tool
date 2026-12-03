from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from .common import CliError


def checkout() -> Path:
    source = Path(__file__).resolve()
    if not source.is_file():
        raise CliError("this command needs a repository checkout.")
    root = source.parents[3]
    if not (root / "sandbox" / "Dockerfile").is_file() or not (root / "pcctl" / "__init__.py").is_file():
        raise CliError("this command needs a repository checkout.") from None
    return root


def manifest_path() -> Path:
    return checkout() / "sandbox" / "manifest.json"


def default_manifest() -> dict[str, object]:
    return {
        "ubuntu": "26.04",
        "claude_code": "stable",
        "codex": "0.172.0",
        "blender": "5.3.0",
        "blender_sha256": "dacb8264197a3f7fda6001285a5a506fc97ee943881261c2c3bd63c882f22e05",
        "freecad": "1.1.4",
        "miniforge": "26.9.4-2",
        # The CUDA image: NVIDIA's packages for this Ubuntu release (the driver stays on the host). A driver runs
        # programs built with its own CUDA version or an older one, never a newer one: keep this at or below what the
        # drivers of the hosts support (`nvidia-smi` prints it as "CUDA Version"; `snapshot` reads it here).
        "cuda": "13.2",
        "with_3d": True,
        "with_firefox": True,
        "agent_sudo": True,
        # Names that must not appear in the image, as whole words in file names: applications of the workstation
        # that have no business on a machine for agents. `audit` also looks for the identity of whoever builds.
        "never_include": [
            "steam",
            "steamapps",
            "telecamere",
            "attack-shark",
            "discord",
            "strata-monitor",
            "rete-mesh",
            "claude-desktop",
            "chatgpt-desktop",
        ],
    }


def load_manifest() -> dict[str, object]:
    doc = default_manifest()
    source = Path(__file__).resolve()
    path = (source.parents[2] if source.is_file() else source.parents[1].parent) / "manifest.json"
    try:
        with path.open(encoding="utf-8") as f:
            doc.update(cast(dict[str, object], json.load(f)))
    except FileNotFoundError:
        pass
    except ValueError as e:
        raise CliError(f"{path} is not valid JSON: {e}") from None
    return doc
