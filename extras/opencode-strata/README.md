# opencode + Strata launcher

Not part of pcctl: a companion for a PC where [OpenCode](https://github.com/anomalyco/opencode) (2.x) runs on a
local model served by [Strata](https://github.com/Niko1221/Strata). The file `opencode` is a small Python
launcher that sits in front of the real program, so that typing `opencode` is all it takes:

- when the command needs the model and Strata is not serving, it starts the saved Strata preset and shows a
  loading bar (percentage, what Strata is doing, elapsed time) until the model answers, then runs OpenCode;
- when OpenCode closes (also when its terminal window is closed) and no other OpenCode started this way is
  still open, it stops Strata, which gives the graphics memory back;
- everything that does not need the model (`opencode --version`, `opencode mcp ...`, a run with
  `--model other/model`) goes straight to the real program.

```
Strata · modello locale  ██████████████████░░░░░░░░░░░░░░░░░░  52%  Caricamento del modello in memoria…  0:28
```

## Install

It expects the real program in `~/.opencode/bin/opencode` (where OpenCode's installer puts it), the `strata`
command on the PATH, and OpenCode configured with a provider named `strata` (`strata connect opencode --write`).

```
install -m 755 extras/opencode-strata/opencode ~/.local/bin/opencode    # ~/.local/bin before ~/.opencode/bin on PATH
```

The Strata preset it starts is called `opencode`. On the machine this was written for (RTX 4070 SUPER 12 GB,
30 GB of RAM, Strata allowed at most 8 GB of VRAM) it was saved with:

```
strata launch --family inkling-2-mini --model SQ-10 --context 64k --data-dir /mnt/cusu/strata/models \
    --kv fp8 --set vram-experts-gb=3.5 --set ram-experts-gb=5.4 --set chunk=512 --save-preset opencode --yes --no-tui
```

(6.9 GB of VRAM at rest, 7.9 GB at the peak of a 60k-token prompt, about 51 tokens per second. With Strata
0.2.23 `--vram-reserve-mib` alone does not cap the process: the conversation cache grows into the room it
frees, so the pools are sized by hand.)

## Settings

| Variable | Effect |
| --- | --- |
| `OPENCODE_NO_STRATA=1` | leave Strata alone: neither start it nor stop it |
| `OPENCODE_KEEP_STRATA=1` | start it when needed, but leave it running when OpenCode closes |
| `OPENCODE_STRATA_PRESET=NAME` | the Strata preset to start (default `opencode`) |

Logs of the last start and stop, and the time the last start took (the bar is paced on it), are in
`~/.local/state/opencode-strata/`.
