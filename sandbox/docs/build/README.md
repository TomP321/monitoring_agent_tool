# Building and publishing the images

[Back to the quick start](../../README.md) · [all the guides](../README.md)

## What gets into the image, and what cannot

The image is **built from a list, not copied from the disk**. `sandbox/Dockerfile` names every package and every
download; the build context is the repository, filtered by `Dockerfile.dockerignore` down to the pcctl sources
and `sandbox/image/`. Nothing in the home directory of whoever builds — applications, browser profiles, logins,
keys — is ever sent to the builder, so it cannot end up in a layer.

Two commands make that visible:

```
sandbox/sandboxctl snapshot     # versions found on this machine -> manifest.json; and the list of what stays out
sandbox/sandboxctl audit IMAGE  # looks inside a built image
```

`audit` fails when it finds: a credential file (`.credentials.json`, `auth.json`, SSH keys, keyrings, browser
cookie stores, `.netrc`, ...), a private key, a secret in the image environment, anything in a home directory,
one of the names in `manifest.json` → `never_include` (the applications that have no business there), or the
builder's user name, host name or git identity anywhere in files or in the image history. `build` runs it and
refuses to push an image that does not pass.

Accounts are attached to a **container**, never to the image (see [accounts](../deploy/README.md#accounts)), and what agents store while working
lives in the `home` volume of that container.

## Build

```
sandbox/sandboxctl snapshot                       # optional: pin the versions this machine runs
sandbox/sandboxctl build -t tomp32/agent-sandbox:cpu --push      # makes :cpu and :cuda
sandbox/sandboxctl build -t tomp32/agent-sandbox:cpu --flavor headless --push   # :cpu-headless and :cuda-headless
sandbox/sandboxctl build -t tomp32/agent-sandbox:cpu --only plain --flavor all \
                         --platform linux/amd64,linux/arm64 --push              # :cpu, :cpu-headless for PCs and Macs
```

`--platform` builds one image per tag for several architectures; each machine pulls its own. On an x86-64
machine ARM64 is emulated: register QEMU once (`docker run --privileged --rm tonistiigi/binfmt --install
arm64`, until the next reboot) and use Docker's containerd image store (the default since Docker 29). The
emulated build takes about 20 minutes per image on a 24-thread machine. The CUDA images stay x86-64 only.

`build` makes **two images** from the same Dockerfile and audits both (a tag ending in `:cpu` gets its pair
`:cuda`; any other tag `T` gets `T-cuda`). The public images on Docker Hub, pulled without logging in:

| Tag | | Size to pull |
|---|---|---|
| `...:cpu` | runs anywhere, with or without a graphics card | about 3.5 GB |
| `...:cuda` | the same plus NVIDIA's CUDA toolkit (`nvcc`, libraries, headers) and cuDNN, for hosts with an NVIDIA card | about 8 GB |
| `...:cpu-headless` | `:cpu` without the desktop (no GNOME, no screen, no video) | about 3.3 GB |
| `...:cuda-headless` | `:cuda` without the desktop | about 7.9 GB |

The headless images are only a little smaller (Firefox, LibreOffice and Blender bring most of the graphics
libraries anyway): what they save is the desktop's processes and memory in every container, not download.
`--flavor headless` builds the two headless images (tags `T-headless` and `T-cuda-headless`, or from `:cpu`
`:cpu-headless` and `:cuda-headless`), `--flavor all` the four.

`--only plain` or `--only cuda` builds one. Both images can use a card for Blender and video encoding; the
`-cuda` one is for work that compiles or links against CUDA. **The CUDA version must not be newer than what
the hosts' drivers support** (a driver runs its own CUDA version or older; with a newer toolkit, GPU code
compiles and then silently does nothing). `nvidia-smi` prints the supported version as "CUDA Version";
`snapshot` writes this machine's into `manifest.json` (`"cuda": "13.2"`), and the sandbox warns in its log at
start when image and host do not match. When NVIDIA has no packages of that version for the image's Ubuntu
release, they are taken from its repository for an earlier release.

`manifest.json` holds the versions (Ubuntu, Claude Code, Codex, Blender, FreeCAD, Miniforge, CUDA) and the
switches (`with_3d`, `with_firefox`, `agent_sudo`). `--no-3d` builds smaller images without the 3D applications. The engine is
`docker` (or `podman`); `SANDBOX_DOCKER="sudo docker"` when your user is not in the docker group.
