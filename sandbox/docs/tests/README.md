# `sandboxctl test`

[Quick start](../../README.md) · [guides](../README.md)

```
sandboxctl test DIR --quick                                   # part one only: seconds, no tokens
sandboxctl test DIR                                           # the agent that is logged in, its default model
sandboxctl test DIR --agent claude --model claude-opus-5-5    # also claude-sonnet-5-5, claude-haiku-5-5
sandboxctl test DIR --agent codex --model gpt-6.2-sol         # also gpt-6.1-terra
sandboxctl test DIR --only 1,4,9 -j 3 --timeout 45            # some jobs, three at a time, minutes per job
sandboxctl test DIR --list
SANDBOX_API_KEY=sbx_... sandboxctl test --url https://sandbox.example.org     # a sandbox elsewhere
```

**Part one**, without an agent: the address answers, no key gives 401, the key opens it, MCP lists its tools,
`shell` runs, a screenshot comes back (desktop images), the monitor has the command in its journal.

**Part two**, ten jobs for the agent inside, each in its own MCP session and container. A job passes when the
agent answered and these files are in `out/`:

| # | Job | Files checked |
|---|---|---|
| 1 | solve x³ − 3x + 1 = 0, plot it | `solution.md`, `plot.png`; the roots in the answer |
| 2 | market analysis in Word | `market_analysis.docx`, `.pdf` |
| 3 | 3D building from coordinates (OpenStreetMap) | `building.glb`, `building.stl`, `render.png`, `notes.md` |
| 4 | mortgage spreadsheet with formulas | `mortgage.xlsx`; the payment in the answer |
| 5 | 7 slides on renewable energy | `renewables_italy.pptx`, `.pdf` |
| 6 | L-bracket in FreeCAD | `bracket.FCStd`, `.step`, `.stl`, `render.png`, `datasheet.md` |
| 7 | unit converter web page, tried in Firefox | `converter.html`, `screenshot.png` |
| 8 | analysis of a sales CSV with planted errors | `report.md`, `sales_clean.csv`, 3 PNG |
| 9 | Sudoku solver with pytest tests | `sudoku.py`, `test_sudoku.py`, 3 files in `examples/` |
| 10 | Blender scene rendered with Cycles | `mug.png`, `mug.blend` |

On a headless image the jobs ask for the batch equivalent instead of opening the work on the desktop.

Results: one `ok` / `FAIL` line per job; answers in `DIR/test-results/`; the files, video and logs in
`DIR/sessions/<session>/` (the session of each job is in `summary.md`). Exit status 0 when all passed.

Cost: the jobs run on the sandbox's account. With the default models, three at a time: Claude Opus 5.5 12 minutes
and about $8 at API prices, GPT-6.2 Sol 10 minutes and about $1.4 ([benchmark](../../../benchmark/README.md)).
Claude Sonnet: 8 minutes and about $2.

| If | Then |
|---|---|
| the address does not answer | `sandboxctl start DIR`, `sandboxctl status DIR`, `cd DIR && docker compose logs --tail 50 sandbox proxy` |
| "not logged in" | `sandboxctl login DIR` |
| a job waits before starting | every container is working: use a smaller `-j` |
| a file is missing | read the job's answer in `DIR/test-results/` |

Source: [`jobs.py`](../../src/sandboxctl/testing/jobs.py) and [`runner.py`](../../src/sandboxctl/testing/runner.py).
