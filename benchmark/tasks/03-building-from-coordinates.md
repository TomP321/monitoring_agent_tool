# 3. 3D building from coordinates

Job `building-from-coordinates` of `sandboxctl test`. The prompt the agent receives on a desktop image:

```text
Starting from the geographic coordinates 45.48480, 9.20100 (WGS84, Milan), find the building that stands at that point using open data (OpenStreetMap: footprint, height or number of floors, parts with different heights if any) and rebuild it as a 3D model in metres.
Put in out/: building.glb and building.stl, render.png (a perspective view of the building) and notes.md with the building you identified, the source of the data, the dimensions you derived and the simplifications you made.
Reply with which building it is, its main dimensions and what out/ contains.
```

Passes when the agent answered and `out/` holds: `building.glb`, `building.stl`, `render.png`, `notes.md`.

Source: [`jobs.py`](../../sandbox/src/sandboxctl/testing/jobs.py).
