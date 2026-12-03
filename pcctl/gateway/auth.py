"""Load API keys from the existing configuration sources."""

import os
from collections.abc import Mapping
from pathlib import Path


def load_keys(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """{key: name} from PCCTL_GATEWAY_KEYS (file) and PCCTL_GATEWAY_KEY."""
    env = os.environ if environ is None else environ
    keys: dict[str, str] = {}
    path = env.get("PCCTL_GATEWAY_KEYS")
    if path:
        with Path(path).open(encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                name, sep, key = line.partition(":")
                if not sep:
                    name, key = f"key{n}", line
                if key.startswith("sha256:"):  # only the digest is stored: the file does not give keys away
                    digest = key[7:].strip().lower()
                    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                        raise ValueError(f"{path}:{n}: sha256: must be followed by 64 hexadecimal digits")
                    keys["sha256:" + digest] = name.strip() or f"key{n}"
                    continue
                if len(key.strip()) < 16:
                    raise ValueError(f"{path}:{n}: an API key must have at least 16 characters")
                keys[key.strip()] = name.strip() or f"key{n}"
    for n, item in enumerate((env.get("PCCTL_GATEWAY_KEY") or "").replace(",", " ").split(), 1):
        name, sep, key = item.partition(":")
        if not sep:
            name, key = f"env{n}", item
        if len(key) < 16:
            raise ValueError("PCCTL_GATEWAY_KEY: an API key must have at least 16 characters")
        keys[key] = name or f"env{n}"
    return keys
