"""Format agent stream events for a terminal."""

import json
import shutil
import textwrap
from collections.abc import Iterable
from typing import Any

type Wire = dict[str, Any]

RESET, BOLD, DIM = "\033[0m", "\033[1m", "\033[2m"
BLUE, GREEN, YELLOW, RED, CYAN, MAGENTA = (f"\033[{c}m" for c in (34, 32, 33, 31, 36, 35))
OUT_LINES = 12  # lines of a command's output shown


def width() -> int:
    """Return the bounded terminal width."""
    return max(40, min(shutil.get_terminal_size((100, 30)).columns, 160))


def clip(text: object, lines: int = OUT_LINES) -> list[str]:
    """Limit output to a bounded number of terminal lines."""
    rows = str(text or "").rstrip("\n").splitlines()
    w = width() - 4
    shown = [r if len(r) <= w else r[: w - 1] + "…" for r in rows[:lines]]
    if len(rows) > lines:
        shown.append(f"… {len(rows) - lines} more lines")
    return shown


def say(text: object, color: str = "") -> None:
    """Print wrapped text."""
    for para in str(text).strip().splitlines() or [""]:
        for row in textwrap.wrap(para, width() - 2) or [""]:
            print(f"{color}{row}{RESET if color else ''}")


def block(rows: Iterable[str], color: str = DIM) -> None:
    """Print an indented output block."""
    for r in rows:
        print(f"{color}  │ {r}{RESET}")


def tool_use(name: str, inp: object) -> None:
    """One line (and maybe a body) for a tool call of Claude Code."""
    inp = inp if isinstance(inp, dict) else {}
    if name == "Bash":
        print(f"{BOLD}{YELLOW}$ {RESET}{YELLOW}{inp.get('description') or ''}{RESET}")
        block(clip(inp.get("command"), 8), YELLOW)
    elif name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        print(f"{BOLD}{MAGENTA}✎ {name}{RESET} {inp.get('file_path') or inp.get('notebook_path') or ''}")
        if name == "Write":
            block(clip(inp.get("content"), 6))
    elif name == "Read":
        print(f"{CYAN}◉ Read{RESET} {inp.get('file_path') or ''}")
    elif name in ("Grep", "Glob"):
        print(f"{CYAN}◉ {name}{RESET} {inp.get('pattern') or ''} {inp.get('path') or ''}")
    elif name in ("WebFetch", "WebSearch"):
        print(f"{CYAN}◉ {name}{RESET} {inp.get('url') or inp.get('query') or ''}")
    elif name == "TodoWrite":
        print(f"{CYAN}☰ plan{RESET}")
        for t in inp.get("todos") or []:
            mark = {"completed": "✓", "in_progress": "▸"}.get(t.get("status"), "·")
            print(f"  {mark} {t.get('content') or t.get('activeForm') or ''}")
    elif name.startswith("mcp__pc__"):
        args = {k: v for k, v in inp.items() if k != "screenshot"}
        print(f"{BOLD}{GREEN}🖱 {name[9:]}{RESET} {json.dumps(args, ensure_ascii=False)[: width() - 12]}")
    else:
        print(f"{CYAN}◉ {name}{RESET} {json.dumps(inp, ensure_ascii=False)[: width() - len(name) - 4]}")


def tool_result(b: Wire) -> None:
    """Print a recorded tool result."""
    content = b.get("content")
    if isinstance(content, list):
        content = "\n".join(c.get("text", "[image]" if c.get("type") == "image" else "") for c in content)
    block(clip(content), RED if b.get("is_error") else DIM)


def claude_event(e: Wire, state: Wire) -> None:
    """Render a Claude Code stream event."""
    kind = e.get("type")
    if kind == "system" and e.get("subtype") == "init":
        state["model"] = e.get("model")
        print(f"{DIM}Claude Code · {e.get('model') or ''} · {e.get('cwd') or ''}{RESET}\n")
    elif kind == "assistant":
        for b in (e.get("message") or {}).get("content") or []:
            if b.get("type") == "text" and b.get("text", "").strip():
                print()
                say(b["text"], BOLD)
            elif b.get("type") == "thinking" and b.get("thinking", "").strip():
                say(b["thinking"][:600], DIM)
            elif b.get("type") == "tool_use":
                tool_use(b.get("name") or "?", b.get("input"))
    elif kind == "user":
        for b in (e.get("message") or {}).get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_result":
                tool_result(b)
    elif kind == "result":
        state["done"] = True
        u = e.get("usage") or {}
        tokens = sum(
            u.get(k) or 0
            for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
        )
        secs = (e.get("duration_ms") or 0) / 1000
        color = RED if e.get("is_error") else GREEN
        print(
            f"\n{BOLD}{color}■ finished{RESET} {DIM}{secs:.0f} s · {e.get('num_turns') or '?'} steps · "
            f"{tokens / 1000:.0f}k tokens{RESET}"
        )


def codex_event(e: Wire, state: Wire) -> None:
    """Render a Codex stream event."""
    kind = e.get("type")
    item = e.get("item") or {}
    it = item.get("type")
    if kind == "thread.started":
        print(f"{DIM}Codex · session {e.get('thread_id')}{RESET}\n")
    elif kind == "item.started" and it == "command_execution":
        print(f"{BOLD}{YELLOW}$ {RESET}{YELLOW}{item.get('command') or ''}{RESET}")
    elif kind == "item.completed":
        if it == "agent_message":
            print()
            say(item.get("text") or "", BOLD)
        elif it == "reasoning":
            say((item.get("text") or "")[:600], DIM)
        elif it == "command_execution":
            color = RED if item.get("exit_code") not in (0, None) else DIM
            block(clip(item.get("aggregated_output")), color)
        elif it == "file_change":
            for c in item.get("changes") or []:
                print(f"{BOLD}{MAGENTA}✎ {c.get('kind') or 'edit'}{RESET} {c.get('path') or ''}")
        elif it == "mcp_tool_call":
            print(
                f"{BOLD}{GREEN}🖱 {item.get('server')}.{item.get('tool')}{RESET} "
                f"{json.dumps(item.get('arguments'), ensure_ascii=False)[: width() - 20]}"
            )
        elif it == "web_search":
            print(f"{CYAN}◉ web search{RESET} {item.get('query') or ''}")
        elif it == "todo_list":
            print(f"{CYAN}☰ plan{RESET}")
            for t in item.get("items") or []:
                print(f"  {'✓' if t.get('completed') else '·'} {t.get('text') or ''}")
        elif it == "error" and "bypass" not in (item.get("message") or ""):
            say(item.get("message") or "", RED)
    elif kind == "turn.completed":
        state["done"] = True
        u = e.get("usage") or {}
        print(
            f"\n{BOLD}{GREEN}■ finished{RESET} {DIM}{((u.get('input_tokens') or 0) + (u.get('output_tokens') or 0)) / 1000:.0f}k tokens{RESET}"
        )
    elif kind == "turn.failed":
        state["done"] = True
        say(f"■ failed: {(e.get('error') or {}).get('message') or ''}", RED)
