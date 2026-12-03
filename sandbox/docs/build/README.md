# Building the images

[Quick start](../../README.md) · [guides](../README.md)

```
sandbox/sandboxctl snapshot                               # optional: pin the versions this machine runs -> manifest.json
sandbox/sandboxctl build -t USER/agent-sandbox:cpu --only plain --flavor all \
                         --platform linux/amd64,linux/arm64 --push      # :cpu, :cpu-headless for PCs and Apple Silicon
sandbox/sandboxctl build -t USER/agent-sandbox:cpu --only cuda --flavor all --push     # :cuda, :cuda-headless (x86_64)
sandbox/sandboxctl audit IMAGE [--platform linux/arm64]
```

- `--flavor desktop|headless|all`, `--only plain|cuda|both`, `--no-3d`, `--no-cache`.
- ARM64 on an x86_64 machine is emulated: `docker run --privileged --rm tonistiigi/binfmt --install arm64` once
  per boot, and Docker's containerd image store. About 20 minutes per image.
- [`manifest.json`](../../manifest.json): versions (Ubuntu, Claude Code, Codex, Blender, FreeCAD, Miniforge, CUDA)
  and switches (`with_3d`, `with_firefox`, `agent_sudo`).
- The CUDA version must not be newer than the hosts' drivers support.
- Releases are built by the [release workflow](../../../.github/workflows/release.yml) from a tag `vX.Y.Z`:
  natively on each architecture, audited, published as `X.Y.Z-cpu`, ... with a build attestation
  (`gh attestation verify oci://tomp32/agent-sandbox:X.Y.Z-cpu --repo TomP321/monitoring_agent_tool`).

The CLI sources live in [sandboxctl](../../src/sandboxctl/README.md), and the image services in
[sandboxd](../../image/lib/sandboxd/README.md). The checkout launcher needs no build.
`make sandboxctl` from the repository root makes the executable single-file release in `dist/sandboxctl`.
`build` and `snapshot` still need a checkout.

## What gets into the image, and what cannot

The image is built from a list, not copied from a disk: the [`Dockerfile`](../../Dockerfile) names every package
and download, and [`Dockerfile.dockerignore`](../../Dockerfile.dockerignore) lets only the pcctl sources and
`sandbox/image/` into the build. Nothing from the builder's home can reach a layer.

`audit` proves it on the built image and `build` refuses to push one that fails: no credential file, no private
key, no secret in the environment, nothing in a home directory, none of the names in `never_include`, no trace
of the builder's user name, host name or git identity. Accounts are attached to a container, never to the image.
