# The record

[Quick start](../../README.md) · [guides](../README.md)

Always on, whether or not anybody asks:

| Record | What |
|---|---|
| activity journal | prompts, commands, file changes, end of turns, every screenshot, click and key press, per agent |
| program starts | every program started in a container, with its command line |
| screen video | the virtual monitor, continuously (MP4, 5-minute segments); headless: each task as a terminal recording |
| resource use | CPU, memory, disk, network, GPU every 5 s |
| agents' tokens | per request: tokens, model, estimated cost; the subscription's 5-hour and weekly limits |

Agents are root in their container and could alter what is written there. So the `monitor` container mounts the
homes read-only and copies everything to `records/` on the host within seconds. Its copy only grows: a deleted
or rewritten original stays, and the tampering is noted as an event.

```
GET /monitor/status                     is it recording, how fresh is each source
GET /monitor/log?since=2h&agent=claude&kinds=shell,file&grep=text
GET /monitor/exec?since=30m&grep=curl
GET /monitor/usage?since=2h             resources and tokens      /monitor/usage/agents?since=1d   per session
GET /monitor/limits?since=1d            the subscription windows
GET /monitor/recordings/                the videos                /monitor/events   what was tampered with
GET /monitor/sessions/                  the session folders
```

Same address and API key as the sandbox. `&format=json` where it makes sense.

## One folder per session

`sessions/<session id>/` on the host, for every MCP session:

| | |
|---|---|
| `session.json` | client, key name, start, end, calls per tool |
| `messages/transcript.md` | the conversation, with pictures |
| `input/`, `output/` | what the client sent; the answers and the files the agents returned |
| `screenshot/` | every picture returned |
| `video/` | the screen during the session and during each of its tasks |
| `terminal/` | each task as a terminal recording (`.cast`, `.txt`, `.html`) |
| `log/` | `transcript.jsonl`, `journal.log`, `exec.log`, `usage.txt` |

The monitor completes a folder two minutes after the session goes quiet.

## What it does not guarantee

- An agent that is root can stop being recorded from then on. Not unseen: the recorder restarts, and the
  silence shows in `/monitor/events`. What happened before is already outside.
- Statically linked programs do not announce their own start.

Source: [`sandbox-monitor`](../../image/bin/sandbox-monitor), [`sandbox-exectrace`](../../image/bin/sandbox-exectrace),
[`sandbox-recorder`](../../image/bin/sandbox-recorder), [`sandbox-usage`](../../image/bin/sandbox-usage),
[`sessionlog/`](../../../pcctl/sessionlog/README.md).
