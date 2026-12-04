# 10. Blender scene

Job `blender-scene` of `sandboxctl test`. The prompt the agent receives on a desktop image:

```text
In Blender (from a script) make a small product scene: a coffee mug with a handle and a saucer, glossy white ceramic, on a wooden table, soft three-point lighting, a 35 mm camera slightly from above.
Render out/mug.png at 1280 × 960 with Cycles (on the graphics card if the machine has one, otherwise on the CPU; choose a reasonable number of samples, say which and how long it took) and save out/mug.blend.
Open the scene in Blender on the desktop, look at it and close Blender before you finish.
Reply with the render time and what is in the scene.
```

On a headless image the desktop step is replaced by:

```text
Look at mug.png before you finish, to check the scene.
```

Passes when the agent answered and `out/` holds: `mug.png`, `mug.blend`.

Source: [`jobs.py`](../../sandbox/src/sandboxctl/testing/jobs.py).
