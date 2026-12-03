"""Build and publish images."""

from __future__ import annotations

import importlib
import shlex
import sys
from typing import cast

from .audit import audit
from .common import CliError, out, run
from .configuration import Configuration
from .engine import discover_engine, engine_call, engine_command
from .images import ImageKind, variant_tag
from .manifest import checkout, load_manifest
from .options import BuildOptions
from .snapshot import fetch_text


def cmd_build(configuration: Configuration, args: BuildOptions) -> int:
    """Build the requested image variants."""
    repo = checkout()
    doc = load_manifest()
    eng = discover_engine(configuration)
    rev = run(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"]).stdout.strip() or "unknown"
    if run(["git", "-C", str(repo), "status", "--porcelain"]).stdout.strip():
        rev += "-dirty"
    sys.path.insert(0, str(repo))
    pcctl_version = cast(str, importlib.import_module("pcctl").__version__)

    build_args = {
        "UBUNTU_VERSION": doc["ubuntu"],
        "CLAUDE_CODE_VERSION": doc["claude_code"],
        "CODEX_VERSION": doc["codex"],
        "BLENDER_VERSION": doc["blender"] if doc["with_3d"] and not args.no_3d else "",
        "BLENDER_SHA256": doc.get("blender_sha256") or "",
        "FREECAD_VERSION": doc["freecad"] if doc["with_3d"] and not args.no_3d else "",
        "WITH_3D": "0" if args.no_3d or not doc["with_3d"] else "1",
        "WITH_FIREFOX": "1" if doc["with_firefox"] else "0",
        "AGENT_SUDO": "1" if doc["agent_sudo"] else "0",
        "IMAGE_VERSION": pcctl_version,
        "IMAGE_REVISION": rev,
    }
    build_args["MINIFORGE_VERSION"] = doc["miniforge"]
    cuda = str(doc["cuda"])
    if "cuda" in (["plain", "cuda"] if args.only == "both" else [args.only]):
        build_args["CUDA_REPO"] = cuda_repo(cuda, cast(str, doc["ubuntu"]))
    build_args["CUDA_PACKAGES"] = doc.get("cuda_packages") or (
        f"cuda-toolkit-{cuda.replace('.', '-')} libcudnn9-cuda-{cuda.split('.')[0]} libcudnn9-dev-cuda-{cuda.split('.')[0]}"
    )
    kinds = [ImageKind.PLAIN, ImageKind.CUDA] if args.only == "both" else [ImageKind(args.only)]
    platforms = [p.strip() for p in (args.platform or "").split(",") if p.strip()]
    if ImageKind.CUDA in kinds and any(not p.endswith("/amd64") for p in platforms):
        raise CliError("the CUDA images are for x86-64 hosts with an NVIDIA card: for other platforms add --only plain")
    flavors = {"desktop": [True], "headless": [False], "all": [True, False]}[args.flavor]
    variants = [(k, desk) for desk in flavors for k in kinds]
    tags = {v: variant_tag(args.tag, v[0], desktop=v[1]) for v in variants}
    if args.tag_exact:
        if len(variants) != 1:
            raise CliError("--tag-exact names one image: give --only plain|cuda and --flavor desktop|headless")
        tags = {variants[0]: args.tag}
    env = dict(configuration.environ, DOCKER_BUILDKIT="1")
    for variant in variants:
        cmd = [
            "build",
            "-f",
            str(repo / "sandbox" / "Dockerfile"),
            "-t",
            tags[variant],
            "--build-arg",
            f"VARIANT={variant[0].value}",
            "--build-arg",
            f"DESKTOP={1 if variant[1] else 0}",
        ]
        for k, v in build_args.items():
            cmd += ["--build-arg", f"{k}={v}"]
        if platforms:
            cmd += ["--platform", ",".join(platforms)]
        if args.no_cache:
            cmd.append("--no-cache")
        cmd.append(str(repo))
        out("+ " + " ".join(shlex.quote(c) for c in engine_command(eng, *cmd)))
        if engine_call(eng, *cmd, env=env) != 0:
            raise CliError(f"the build of {tags[variant]} failed")
    if not args.no_audit:
        for variant in variants:
            for platform in platforms or (None,):
                out("")
                if audit(configuration, tags[variant], platform=platform) != 0:
                    raise CliError("the image did not pass the audit: nothing pushed, do not publish it")
    if args.push:
        for variant in variants:
            if engine_call(eng, "push", tags[variant]) != 0:
                raise CliError(f"push of {tags[variant]} failed")
    out(
        "\nImages ready:"
        + "".join(
            f"\n  {tags[v]}"
            + ("   (with CUDA: for hosts with an NVIDIA card" if v[0] is ImageKind.CUDA else "   (runs anywhere")
            + ("" if v[1] else "; no desktop")
            + ")"
            for v in variants
        )
    )
    out(f"Next: sandboxctl init <directory> --image {tags[variants[0]]} --domain <name> --email <address>")
    return 0


def cuda_repo(cuda: str, ubuntu: str) -> str:
    """Find the package repository for the CUDA version."""
    want = f"cuda-toolkit-{cuda.replace('.', '-')}_"
    for release in dict.fromkeys([ubuntu, "24.04", "22.04"]):
        rel = "ubuntu" + release.replace(".", "")
        try:
            if want in fetch_text(f"https://developer.download.nvidia.com/compute/cuda/repos/{rel}/x86_64/"):
                if release != ubuntu:
                    out(f"CUDA {cuda} is not packaged for Ubuntu {ubuntu}: taking it from NVIDIA's {rel} repository")
                return rel
        except OSError:
            continue
    raise CliError(
        f"NVIDIA's repositories do not carry CUDA {cuda} (looked for {want}*): set another `cuda` in manifest.json"
    )
