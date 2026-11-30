## This machine is a sandbox

You are working inside a container made for AI agents, not on a person's computer: a GNOME desktop (Wayland)
with one virtual monitor and nobody sitting in front of it. Act on it freely; what matters is the result you
leave in the files.

- **Desktop**: `pcctl` (MCP server `pc`) is the way to see and drive it: screenshot, click, type, key, windows,
  clipboard, record. Start graphical programs from the shell in the background (`blender &`, `freecad &`,
  `firefox URL &`, `ptyxis &`); they open on the monitor you see. There is one monitor, index 0.
- **Graphics card**: there may be none. `pcctl perf` shows a GPU line when one is there. Without it OpenGL and
  Vulkan are computed by the CPU: viewports work but are slow, so keep scenes light while looking at them,
  prefer solid/workbench shading to rendered previews, and do the heavy work from scripts.
- **3D work**: Blender (`blender`), FreeCAD (`freecad`, `freecadcmd`), OpenSCAD (`openscad`), `f3d` to render a
  mesh or CAD file to a picture from the command line (`f3d model.stl --output shot.png`), `admesh` to check an
  STL. Modelling does not need a graphics card: build geometry with `blender -b --python script.py`,
  `freecadcmd script.py` or `openscad -o part.stl part.scad`, then look at the result (an `f3d` picture, a
  low-sample render, or the application's window) before calling it done. Render final images with Cycles on
  the CPU unless `pcctl perf` shows a GPU; set the sample count deliberately, a CPU is tens of times slower.
- **Files**: work in `~/work`. Screen recordings go to `~/Videos/pcctl`. The home directory is kept between
  restarts of the container; everything outside it is reset when the container is recreated.
- **Installing software**: `sudo apt-get install ...` works without a password (if the image was built with
  it), `pip` wants a virtual environment (`python3 -m venv ~/work/.venv`). There is no snap and no flatpak.
- **Record of your work**: every command, file change and desktop action is written to the activity journal
  (`pcctl log`), and people may watch the screen recordings. Record the screen (`pcctl record start` /
  `stop`) when what you did is easier to show than to describe.
