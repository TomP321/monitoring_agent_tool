# Testing a sandbox: `sandboxctl test` in full

[Back to the quick start](../../README.md) · [all the guides](../README.md)

`sandboxctl test` checks a running sandbox from outside, the way a client sees it: over HTTPS, with an API key,
through MCP. It has two parts.

## Part one: without an agent

A few seconds, no tokens. `--quick` stops after it.

| Check | What a failure means |
|---|---|
| the address answers | the sandbox is stopped (`sandboxctl start DIR`) or the port is wrong |
| without the API key the door is closed (401) | the proxy is not checking keys |
| the API key opens it | wrong key: see `sandboxctl key DIR list --show` |
| MCP: server, tools | the gateway inside does not answer; it also tells whether the image has the desktop |
| shell | commands do not run in the session's container (the launcher, or Docker) |
| screenshot of the desktop | desktop images only: GNOME or the screen capture is down |
| the monitor is recording the screen | desktop images only |
| the monitor has the shell command in its journal | the record kept outside the sandbox is not being written |

## Part two: ten jobs for the agent inside

Each job is a message to the `task` tool in an MCP session of its own, so each runs in its own container. A
job passes when the agent answered and the files it was asked for are in `out/`, not empty; jobs 1 and 4 also
check a figure in the answer.

| # | Job | What the agent must do | Files checked in `out/` |
|---|---|---|---|
| 1 | cubic-equation | solve x³ − 3x + 1 = 0 exactly and numerically, plot it | `solution.md`, `plot.png`; the three roots in the answer |
| 2 | market-report-word | a market analysis of four products as a Word document, with tables, charts and sources | `market_analysis.docx`, `market_analysis.pdf` |
| 3 | building-from-coordinates | find the building at 45.48480, 9.20100 in OpenStreetMap and model it in 3D | `building.glb`, `building.stl`, `render.png`, `notes.md` |
| 4 | mortgage-spreadsheet | an Excel workbook with a loan's parameters, monthly schedule by formulas, summary and chart | `mortgage.xlsx`; the payment (990.55) in the answer |
| 5 | slides-presentation | seven slides on renewable energy in Italy | `renewables_italy.pptx`, `renewables_italy.pdf` |
| 6 | cad-bracket | an L-shaped bracket in FreeCAD from a script | `bracket.FCStd`, `bracket.step`, `bracket.stl`, `render.png`, `datasheet.md` |
| 7 | web-page | a unit converter in one HTML file, tried in Firefox | `converter.html`, `screenshot.png` |
| 8 | data-analysis-csv | analyse a year of sales (attached, with errors planted in it) | `report.md`, `sales_clean.csv`, three PNG charts |
| 9 | program-with-tests | a Sudoku solver in Python with pytest tests | `sudoku.py`, `test_sudoku.py`, three files in `examples/` |
| 10 | blender-scene | a coffee mug scene in Blender, rendered with Cycles | `mug.png`, `mug.blend` |

Together they use what a sandbox is for: the internet (2, 3, 5), LibreOffice (2, 4, 5), Blender (3, 10),
FreeCAD (6), Firefox (7), Python and its libraries (1, 8, 9), files in (8) and files out (all).

On a desktop image jobs 4, 5, 6, 7 and 10 also ask the agent to open its work on the desktop and look at it,
so the screen recording shows it. On a headless image the same jobs ask for the batch equivalent
(`soffice --headless`, `firefox --headless --screenshot`, looking at the rendered picture). `test` sees which
image it is from the tools the sandbox offers.

## Choosing the agent and the model

```
sandboxctl test DIR                                             # the agent that is logged in, its default model
sandboxctl test DIR --agent claude --model claude-opus-5-5
sandboxctl test DIR --agent claude --model claude-sonnet-5-5
sandboxctl test DIR --agent claude --model claude-haiku-5-5
sandboxctl test DIR --agent codex  --model gpt-6.2-sol
sandboxctl test DIR --agent codex  --model gpt-6.1-terra
```

`--agent` is the harness (Claude Code or Codex); when it is left out, the one that has a login in the sandbox
is used, Claude Code when both have. `--model` is passed to that harness as it is, so any model its account
can use works; left out, the sandbox's own choice applies (`SANDBOX_CLAUDE_MODEL`, `SANDBOX_CODEX_MODEL`, see
[deploy](../deploy/README.md#accounts)).

## Options

| Option | |
|---|---|
| `--quick` | part one only |
| `--list` | print the ten jobs and stop |
| `--only 1,4,9` | run only these jobs |
| `-j N` | N jobs at a time (default 1). Each job is a container of up to `SANDBOX_WORKER_MEMORY` (8 GB), and at most `SANDBOX_MAX_WORKERS` (6) run at once |
| `--timeout MIN` | minutes to wait for one job (default 45). A job that takes longer is reported as failed and goes on in the sandbox |
| `--url URL` | test a sandbox that is elsewhere, without its folder: its API key in `$SANDBOX_API_KEY`, and `--cacert local-ca.pem` if it is a `--local` one |

The command ends with status 0 when everything passed, so it can be used in a script.

## What it costs

The jobs run on the account attached to the sandbox. Measured on this project's workstation (one job at a
time, desktop image): about 30 minutes and $9 at API prices for the ten jobs with Claude Opus, about 17
minutes and $1.2 with GPT-6.2 Sol. On a subscription nothing is billed per job, but the tokens count against
its 5-hour and weekly limits: `GET /monitor/limits` shows them (see [monitoring](../monitoring/README.md)).

## Where the results are

- On the terminal: one line per job, `ok` or `FAIL` with the reason.
- `DIR/test-results/<date>-<agent>-<model>/`: `summary.md` and one file per job with the message, the answer
  and the list of files.
- `DIR/sessions/<session id>/`: the files themselves (`output/`), the screenshots, the screen video of the
  job's container and the logs, kept by the monitor. The session id of each job is in `summary.md`.

## When something fails

| What you see | What to do |
|---|---|
| `Docker is not reachable`, `permission denied` | start Docker; on Linux your user must be in the `docker` group (log out and in after adding it), or set `SANDBOX_DOCKER="sudo docker"` |
| the address does not answer | `sandboxctl start DIR`, then `sandboxctl status DIR`; logs: `cd DIR && docker compose logs --tail 50 sandbox proxy` |
| the sandbox refused the task: not logged in | `sandboxctl login DIR` |
| a job waits a long time before it starts | every container is taken by a job that is still working (`SANDBOX_MAX_WORKERS`): `test` waits for a free one; use a smaller `-j` |
| a file is missing in `out/` | read the job's answer in `DIR/test-results/`: the agent says what it could not do |

## Testing a sandbox on another machine

```
export SANDBOX_API_KEY=sbx_...
python3 sandboxctl test --url https://sandbox1.example.org --agent claude --model claude-sonnet-5-5
```

The results go to `./sandbox-test-results/`.
