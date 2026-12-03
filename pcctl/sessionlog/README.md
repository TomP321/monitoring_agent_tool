# Session log

An MCP session's persistent transcript and files. The gateway creates a record when a remote session opens,
records each call and closes it when the client ends the session. The sandbox monitor copies the records.

- `common`: wire types, timestamp and attachment-name formatting.
- `storage`: lifecycle, session metadata, attachment storage and lock.
- `transcript`: request and result attachments, Markdown messages and JSON lines.
- `__init__`: compatibility imports.

`PCCTL_SESSIONS_DIR` defaults to the pcctl state directory's `sessions/`. Each UUID-named folder contains:

| File or folder | Contents |
| --- | --- |
| `session.json` | Client, API key name, address, times, call counts and busy state |
| `screenshot/`, `video/` | Pictures and recordings returned to the client |
| `input/`, `output/` | Request and response files and task messages/answers |
| `log/transcript.jsonl` | Tool request, result and relative attachment references |
| `messages/` | Readable transcript and separate task-answer Markdown files |

The monitor adds its own video, activity, program and resource records. Each file is preserved even when sent
twice: collision suffixes avoid overwriting. Busy counts are updated before a potentially long call;
a failed call decrements the count without producing a transcript. The lock covers the metadata and
transcript updates. Large text blocks are clipped to 200,000 characters in JSON lines and 20,000 in Markdown.
Session recording is best effort; a record-writing failure must not interrupt the client response.
