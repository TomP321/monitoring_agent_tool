import json
import re
import shutil
import subprocess
from pathlib import Path

from .context import Context


class Graphics(Context):
    def cuda_match(self, nvidia: str) -> None:
        """A driver runs CUDA programs of its own version or older: say so loudly when the toolkit of this image
        is newer than the host's driver, because the symptom (kernels that silently do nothing) is hard to read."""
        try:
            with Path("/usr/local/cuda/version.json").open(encoding="utf-8") as f:
                have = json.load(f)["cuda"]["version"]
            m = re.search(
                r"CUDA Version:\s*(\d+)\.(\d+)",
                subprocess.run([nvidia], capture_output=True, text=True, timeout=15).stdout,
            )
            if m and tuple(int(x) for x in have.split(".")[:2]) > (int(m.group(1)), int(m.group(2))):
                self.say(
                    f"WARNING: this image has the CUDA {have} toolkit but the host's driver supports CUDA up to "
                    f"{m.group(1)}.{m.group(2)}: programs built here will not run on the card. Update the host's "
                    "driver, or build the image with a matching `cuda` version in manifest.json."
                )
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            pass

    def describe_graphics(self) -> None:
        """One line in the log about what will draw the screen, because that is the first thing one asks when a
        3D application is slow."""
        if not self.config.desktop:
            nvidia = shutil.which("nvidia-smi")
            r = None
            if nvidia:
                try:
                    r = subprocess.run(
                        [nvidia, "--query-gpu=name,memory.total", "--format=csv,noheader"],
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                except (OSError, subprocess.SubprocessError):
                    r = None
            if nvidia and r and r.returncode == 0 and r.stdout.strip():
                self.say(
                    f"graphics: {r.stdout.strip().splitlines()[0]} available for compute (CUDA/OptiX/NVENC); no desktop"
                )
                self.cuda_match(nvidia)
            else:
                self.say("graphics: no GPU and no desktop (headless image): 3D renders run on the CPU")
            return
        nodes = [
            n
            for n in ([entry.name for entry in Path("/dev/dri").iterdir()] if Path("/dev/dri").is_dir() else [])
            if n.startswith("renderD")
        ]
        nvidia = shutil.which("nvidia-smi")
        if nvidia:
            try:
                r = subprocess.run(
                    [nvidia, "--query-gpu=name,memory.total", "--format=csv,noheader"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
            except (OSError, subprocess.SubprocessError):
                r = None
            if nvidia and r and r.returncode == 0 and r.stdout.strip():
                self.say(
                    f"graphics: {r.stdout.strip().splitlines()[0]} available for compute (CUDA/OptiX/NVENC); "
                    f"render nodes: {', '.join(nodes) or 'none'}"
                )
                self.cuda_match(nvidia)
                return
        self.say(
            "graphics: "
            + (
                f"render nodes {', '.join(nodes)}"
                if nodes
                else "no GPU: the desktop and OpenGL/Vulkan applications are drawn on the CPU (Mesa llvmpipe/lavapipe)"
            )
        )
