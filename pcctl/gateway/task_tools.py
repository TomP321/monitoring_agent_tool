"""Remote task, journal and agent tools."""

import time
from typing import cast

from .. import journal, tasks
from ..mcp.models import ToolError, Wire
from .models import ToolSession
from .paths import session_env


def tool_task(session: ToolSession, a: Wire) -> list[Wire]:
    """Start, continue, inspect or list a task."""
    action = a.get("action")
    requested_wait = a.get("wait_s")
    wait = max(0.0, min(float(requested_wait if requested_wait is not None else 90), 1500.0))
    who = session.client_label
    try:
        if action == "list":
            return [{"type": "text", "text": tasks.listing(settings=session.settings.tasks)}]
        if action == "start":
            d, meta, unused_process = tasks.create(
                a.get("agent") or "claude",
                a.get("message"),
                a.get("files"),
                a.get("model"),
                session_env(),
                who,
                settings=session.settings.tasks,
            )
            session.report(
                "task",
                {
                    "id": meta["id"],
                    "agent": meta["agent"],
                    "action": "start",
                    "files": len(meta["turns"][-1]["files_in"]),
                    "msg": a["message"][:300],
                },
                cwd=d,
            )
        elif action == "reply":
            d, meta, unused_process = tasks.reply(
                a.get("id"), a.get("message"), a.get("files"), session_env(), who, settings=session.settings.tasks
            )
            session.report(
                "task",
                {
                    "id": meta["id"],
                    "agent": meta["agent"],
                    "action": "reply",
                    "files": len(meta["turns"][-1]["files_in"]),
                    "msg": a["message"][:300],
                },
                cwd=d,
            )
        elif action == "result":
            d = tasks.task_dir(a.get("id"), settings=session.settings.tasks)
            meta = tasks.load(d)
        else:
            raise ToolError("action must be start, reply, result or list")
        deadline = time.monotonic() + wait
        while True:
            st = tasks.state(d, meta, settings=session.settings.tasks)
            if not st["running"] or time.monotonic() >= deadline:
                break
            time.sleep(1.0)
        if st["running"]:
            return [
                {
                    "type": "text",
                    "text": tasks.summary(d, meta, settings=session.settings.tasks)
                    + f"\nStill working. Ask again with "
                    f"task action=result id={meta['id']} (wait_s up to 1500).",
                }
            ]
        n = st["turn"]
        done, code, msg, info = tasks.turn_result(d, meta, n, settings=session.settings.tasks)
        files = tasks.out_files(d)
        head = f"Task {meta['id']} · {meta['agent']} · message {n} · " + (
            "answer"
            if done and code == 0
            else "lost: the agent stopped without answering"
            if st.get("lost")
            else f"exit code {code}"
        )
        if info.get("total_cost_usd") is not None:
            head += f" · ~${info['total_cost_usd']:.2f} at API prices"
        lines = [head, "", msg or "", ""]
        if files:
            lines.append(f"Files in out/ ({len(files)}):")
            lines += [f"  {rel}  {tasks.human(size)}  {session.link(path)}" for rel, path, size in files]
        else:
            lines.append("No files in out/.")
        lines.append(f"\nContinue with task action=reply id={meta['id']}.")
        return [
            {"type": "text", "text": "\n".join(lines)},
            *tasks.file_blocks(files, session.link, inline=a.get("files_inline") is not False),
        ]
    except tasks.TaskError as e:
        raise ToolError(str(e)) from None


def tool_log(session: ToolSession, a: Wire) -> list[Wire]:
    """Read the activity journal subject to the requested filters."""
    try:
        since = journal.parse_when(a["since"]) if a.get("since") else None
        until = journal.parse_when(a["until"]) if a.get("until") else None
    except ValueError as e:
        raise ToolError(str(e)) from None
    keep = journal.make_filter(
        agent=a.get("agent"),
        acts=bool(a.get("changes")),
        errors=bool(a.get("errors")),
        grep=a.get("grep"),
        since=since,
        until=until,
        kinds=a.get("kinds"),
    )
    if a.get("summary"):
        entries = journal.collect(keep, limit=0, since=since)
        return [{"type": "text", "text": journal.format_summary(entries) or "Nothing recorded."}]
    limit = max(1, min(int(a.get("limit") or 60), 500))
    entries = journal.collect(keep, limit=limit, since=since)
    if not entries:
        return [{"type": "text", "text": "No operations recorded match these filters."}]
    return [{"type": "text", "text": "\n".join(journal.format_entry(e, date=True) for e in entries)}]


def tool_agents(session: ToolSession, unused_args: Wire) -> list[Wire]:
    """Return the daemon agent snapshot in text form."""
    from .. import agents

    return [{"type": "text", "text": agents.format_snapshot(cast(Wire, session.daemon.call("agents")))}]
