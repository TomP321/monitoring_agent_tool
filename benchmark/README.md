# Benchmark

The ten jobs of `sandboxctl test` ([tasks/](tasks/)) done by the sandbox's two default agents, on the same
machine, on 2026-12-04: **Claude Code with `claude-opus-5-5`** and **Codex with `gpt-6.2-sol`**, both at their
default effort, three jobs at a time. Each job runs in its own container, with its own desktop.

| | Claude Code, Opus 5.5 | Codex, GPT-6.2 Sol |
|---|---|---|
| Passed (automatic check) | 10 / 10 | 10 / 10 |
| Quality (blind review, 1-5 per job) | **50 / 50** | 43 / 50 |
| Time, sum of the ten jobs | 32.8 min | **28.1 min** |
| Time, whole run, three at a time | 12 min | **10 min** |
| Cost at API prices | $8.16 | **$1.41** |

Opus did the richer work: more thorough documents, more tests, the better render. Sol was cheaper by a factor
of about six and faster on most jobs.

## Per job

| # | Job | Opus: min | $ | quality | Sol: min | $ | quality | What made the difference |
|---|---|---:|---:|---:|---:|---:|---:|---|
| 1 | [Cubic equation](tasks/01-cubic-equation.md) | 4.7 | 0.39 | 5 | 1.5 | 0.07 | 4 | Sol explains the casus irreducibilis thinly and gives no real summary |
| 2 | [Market analysis in Word](tasks/02-market-report-word.md) | 4.6 | 1.15 | 5 | 3.0 | 0.22 | 4 | Opus: 8 pages, 3 charts, 17 dated sources; Sol: 6 elegant but thinner pages |
| 3 | [3D building from coordinates](tasks/03-building-from-coordinates.md) | 4.3 | 0.66 | 5 | 2.4 | 0.15 | 4 | both find the block at the point, next to the Pirelli Tower; Sol models the tower as well but its answer names only the tower |
| 4 | [Mortgage spreadsheet](tasks/04-mortgage-spreadsheet.md) | 1.3 | 0.43 | 5 | 7.4 | 0.12 | 5 | both 990.55 with live formulas and a chart |
| 5 | [Presentation on renewables](tasks/05-slides-presentation.md) | 3.3 | 1.24 | 5 | 2.9 | 0.28 | 4 | Sol's "chart" is drawn shapes, not a chart |
| 6 | [L-bracket in FreeCAD](tasks/06-cad-bracket.md) | 2.8 | 0.79 | 5 | 1.1 | 0.07 | 5 | both 80 × 60 × 50 mm with every feature, mass checked |
| 7 | [Unit converter web page](tasks/07-web-page.md) | 2.4 | 0.98 | 5 | 2.4 | 0.14 | 4 | Sol shows no message on invalid input |
| 8 | [Sales CSV with planted errors](tasks/08-data-analysis-csv.md) | 3.5 | 0.82 | 5 | 2.5 | 0.11 | 5 | both find the six planted errors and the three missing days |
| 9 | [Sudoku solver with tests](tasks/09-program-with-tests.md) | 2.3 | 0.55 | 5 | 2.1 | 0.09 | 4 | Opus: 32 tests, faster solver; Sol: 24 tests, minimal command line |
| 10 | [Blender scene](tasks/10-blender-scene.md) | 3.6 | 1.15 | 5 | 2.8 | 0.16 | 4 | Sol's ceramic looks matte and its handle is a plain torus |

## The jobs, sped up

The screen of each job's container, as the sandbox recorded it, played faster. The clock in the corner is the
real time elapsed, next to how many times faster the GIF runs.

| | Claude Code, Opus 5.5 | Codex, GPT-6.2 Sol |
|---|---|---|
| 1. Cubic equation | ![Opus, cubic equation](media/opus-01-cubic-equation.gif) | ![Sol, cubic equation](media/sol-01-cubic-equation.gif) |
| 2. Market analysis in Word | ![Opus, market analysis](media/opus-02-market-report-word.gif) | ![Sol, market analysis](media/sol-02-market-report-word.gif) |
| 3. 3D building | ![Opus, building](media/opus-03-building-from-coordinates.gif) | ![Sol, building](media/sol-03-building-from-coordinates.gif) |
| 4. Mortgage spreadsheet | ![Opus, mortgage](media/opus-04-mortgage-spreadsheet.gif) | ![Sol, mortgage](media/sol-04-mortgage-spreadsheet.gif) |
| 5. Presentation | ![Opus, slides](media/opus-05-slides-presentation.gif) | ![Sol, slides](media/sol-05-slides-presentation.gif) |
| 6. FreeCAD bracket | ![Opus, bracket](media/opus-06-cad-bracket.gif) | ![Sol, bracket](media/sol-06-cad-bracket.gif) |
| 7. Web page | ![Opus, web page](media/opus-07-web-page.gif) | ![Sol, web page](media/sol-07-web-page.gif) |
| 8. Sales CSV | ![Opus, sales](media/opus-08-data-analysis-csv.gif) | ![Sol, sales](media/sol-08-data-analysis-csv.gif) |
| 9. Sudoku solver | ![Opus, sudoku](media/opus-09-program-with-tests.gif) | ![Sol, sudoku](media/sol-09-program-with-tests.gif) |
| 10. Blender scene | ![Opus, Blender](media/opus-10-blender-scene.gif) | ![Sol, Blender](media/sol-10-blender-scene.gif) |

## How it was measured

- **Machine**: AMD Ryzen 9 5900X (24 threads), 60 GB of RAM, NVIDIA RTX 4070 SUPER available to the job
  containers; image `tomp32/agent-sandbox:1.5.0-cpu`. One run per model: Opus first, then Sol.
- **Time**: from the start of the job to the agent's answer, as `sandboxctl test` reports it. Jobs ran three at
  a time, so the slower ones shared the machine.
- **Cost**: the tokens the sandbox's monitor recorded for each job, at API prices
  ([`prices.json`](../sandbox/image/share/prices.json)). Both agents ran on subscriptions, so nothing was charged.
- **Quality**: the files and the answer of each job were put in two folders, A and B, in random order, and two
  reviewer agents (Claude Opus 5.5) graded them from 1 to 5 without knowing which model was which: 5 everything
  asked, correct and well presented; 4 complete with small flaws; 3 a real gap or error. They checked the
  substance: roots and payment recomputed, STL sizes measured, tests run, planted CSV errors counted, pages and
  renders looked at. The reviewers belong to the same model family as one of the two agents.
  Job 3 was graded twice: the first brief told the reviewer the building was the Pirelli Tower (Opus 3, Sol 5),
  but the point falls in the three-storey block attached to it (OpenStreetMap way 89444210), so the job was
  graded again with the right facts.
- **Automatic check**: a job passes when the agent answered and the files asked are in `out/` (and, for jobs 1
  and 4, the roots or the payment are in the answer). Each task file says what is checked.

To run it on your own sandbox:

```
sandboxctl test DIR --agent claude --model claude-opus-5-5 -j 3
sandboxctl test DIR --agent codex --model gpt-6.2-sol -j 3
```

Answers in `DIR/test-results/`; each job's files, transcript, video and token count in `DIR/sessions/<session>/`
([tests guide](../sandbox/docs/tests/README.md)).
