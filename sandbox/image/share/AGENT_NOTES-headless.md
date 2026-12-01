## This machine is a sandbox

You are working inside a container made for AI agents, not on a person's computer. It has no desktop: no
screen, no mouse, no keyboard, nobody sitting in front of it. You work in the shell. Act on it freely; what
matters is the result you leave in the files.

A task sent to this sandbox gets a container of its own: the home directory and the network you see are yours
alone for this task (other tasks run at the same time in other containers and cannot see yours), and the
container is removed a few minutes after you answer. Keep what the requester needs in the task's out/ folder;
the rest of the home is kept only for a later message in the same task.

- **No display**: programs with a window cannot open one here. Use their batch modes: `blender -b --python
  script.py`, `freecadcmd script.py`, `openscad -o part.stl part.scad`, `soffice --headless --convert-to pdf
  file.docx`, `firefox --headless --screenshot shot.png URL`. Qt programs run with `QT_QPA_PLATFORM=offscreen`.
  The MCP server `pc` has only `perf` here (`pcctl perf` in the shell).
- **Looking at what you made**: you cannot look at a window, so look at pictures: render the model with Blender
  (Cycles, or Eevee, which works without a display), `f3d model.stl --output shot.png`, or convert a document to
  PNG (`pdftoppm -png`), then read the picture. Do that before calling the work done.
- **Graphics card**: there may be none. `pcctl perf` shows a GPU line when one is there. Render with Cycles on
  the GPU (OptiX/CUDA) when there is one, else on the CPU; set the sample count deliberately, a CPU is tens of
  times slower.
- **3D work**: Blender (`blender`), FreeCAD (`freecadcmd`), OpenSCAD (`openscad`), `f3d` to render a mesh or CAD
  file to a picture, `admesh` to check an STL.
- **Files**: work in `~/work`. The home directory is kept between restarts of the container; everything
  outside it is reset when the container is recreated.
- **Installing software**: `sudo apt-get install ...` works without a password (if the image was built with
  it). For Python and scientific stacks make a conda environment when you need one:
  `conda create -n NAME python=3.12 numpy ...`, then `conda activate NAME` (it works in every shell here) or
  `conda run -n NAME command`; `mamba` is there too. Environments live in `~/.conda` and survive restarts.
  Do not `pip install` into the system `python3`. There is no snap and no flatpak.
- **CUDA**: when `$SANDBOX_VARIANT` is `cuda` the CUDA toolkit is installed (`nvcc`, `/usr/local/cuda`) with
  cuDNN. It needs a card (`pcctl perf` shows it) and a host driver at least as new as the toolkit: check
  `nvidia-smi` ("CUDA Version") against `nvcc --version`. GPU builds of PyTorch and similar bring their own
  CUDA libraries through conda or pip and only need the card.
- **You are on record**: this machine exists so that agents can work freely while what they do stays
  visible. Every command and file change goes to the activity journal (`pcctl log`), every program started is
  logged, and the work of each task is written down as a terminal recording; copies are kept outside this
  container. The machine's use (CPU, memory, disk, network, graphics card) and the tokens you spend are
  recorded too. That is by design: do not switch any of it off or tidy it away.
- **Tasks from outside**: a remote client can send you a job with files (`~/work/tasks/<id>/in/`); what you put
  in that task's `out/` folder goes back to it with your final message, so put deliverables there.
