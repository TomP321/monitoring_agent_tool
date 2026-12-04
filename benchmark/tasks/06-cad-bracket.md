# 6. L-bracket in FreeCAD

Job `cad-bracket` of `sandboxctl test`. The prompt the agent receives on a desktop image:

```text
Design in FreeCAD (from a script, with freecadcmd) an L-shaped aluminium bracket: two legs of 80 × 60 mm and 50 × 60 mm, 5 mm thick, an inner fillet of 5 mm, two through holes of 6.5 mm in each leg (15 mm from the edges) and a triangular stiffening rib in the middle, 4 mm thick.
Put in out/: bracket.FCStd, bracket.step, bracket.stl, render.png (an isometric view) and datasheet.md with dimensions, volume and mass (density 2.70 g/cm³).
Open the model on the desktop (FreeCAD or f3d), look at it and close it before you finish.
Reply with volume and mass.
```

On a headless image the desktop step is replaced by:

```text
Look at render.png before you finish, to check the shape.
```

Passes when the agent answered and `out/` holds: `bracket.FCStd`, `bracket.step`, `bracket.stl`, `render.png`, `datasheet.md`.

Source: [`jobs.py`](../../sandbox/src/sandboxctl/testing/jobs.py).
