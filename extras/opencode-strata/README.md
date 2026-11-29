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
30 GB of RAM, Strata allowed at most 10 GB of VRAM) it was saved with:

```
strata launch --family inkling-2-mini --model SQ-10 --context 64k --data-dir /mnt/cusu/strata/models \
    --kv fp8 --vision gpu --set STRATA_INK_VISION_READER=gpu --set chunk=1024 \
    --set vram-experts-gb=4.2 --set ram-experts-gb=4.7 --save-preset opencode --yes --no-tui
```

Measured: 8.3 GB of VRAM at rest, 8.9 GB at the peak of a 59k-token prompt with a picture, about 53 tokens per
second. What the measurements taught (Strata 0.2.23, Inkling engine 0.1.71):

- `--vram-reserve-mib` alone does not cap the process: the conversation cache grows into the room it frees, so
  the pools are sized by hand (`vram-experts-gb`, `chunk`) and checked with a long prompt.
- Pictures must be read on the card: on the CPU a screenshot takes about 30 s. `--vision gpu` does not reach
  the engine on a card under 24 GB; the environment variable does.
- A conversation that holds a picture is never continued from the cache: from the first screenshot on, every
  turn reads the whole conversation again (about 16 s for 15k tokens, against 1 s for a text-only turn). An
  agent on this model should therefore look at the screen when it needs to, not after every step: pcctl
  registers itself in OpenCode with `PCCTL_FEEDBACK_SCREENSHOT=0` for this reason.

## Settings

| Variable | Effect |
| --- | --- |
| `OPENCODE_NO_STRATA=1` | leave Strata alone: neither start it nor stop it |
| `OPENCODE_KEEP_STRATA=1` | start it when needed, but leave it running when OpenCode closes |
| `OPENCODE_STRATA_PRESET=NAME` | the Strata preset to start (default `opencode`) |

Logs of the last start and stop, and the time the last start took (the bar is paced on it), are in
`~/.local/state/opencode-strata/`.
