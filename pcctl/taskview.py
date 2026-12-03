"""A task's work as it happens, readable: what the agent says, the commands it runs and what they print, the files
it writes, its answer. It follows turn-N.out of a task (Claude Code stream-json or `codex exec --json`) until the
turn ends.

On a machine whose config has `task_window` on (sandbox/), every turn of a task opens this in a window of the
desktop (a terminal of its own, `--window`), so the screen recording shows what the agent is doing even when it works only in its shell.
With `task_cast` on (a sandbox without a desktop, and the desktop one too) the same view is also written as a terminal
recording, asciicast v2 (`--cast FILE`): `asciinema play FILE` replays it, `cat` reads it.

    pcctl task-view TASK_DIR N [--linger S] [--window [--maximize]] [--cast FILE]
"""

import json
import os
import shutil
import subprocess
import sys
import textwrap
import time

from . import config

RESET, BOLD, DIM = "\033[0m", "\033[1m", "\033[2m"
BLUE, GREEN, YELLOW, RED, CYAN, MAGENTA = (f"\033[{c}m" for c in (34, 32, 33, 31, 36, 35))
OUT_LINES = 12  # lines of a command's output shown


def width():
    return max(40, min(shutil.get_terminal_size((100, 30)).columns, 160))


def clip(text, lines=OUT_LINES):
    rows = str(text or "").rstrip("\n").splitlines()
    w = width() - 4
    shown = [r if len(r) <= w else r[: w - 1] + "…" for r in rows[:lines]]
    if len(rows) > lines:
        shown.append(f"… {len(rows) - lines} more lines")
    return shown


def say(text, color=""):
    for para in str(text).strip().splitlines() or [""]:
        for row in textwrap.wrap(para, width() - 2) or [""]:
            print(f"{color}{row}{RESET if color else ''}")


def block(rows, color=DIM):
    for r in rows:
        print(f"{color}  │ {r}{RESET}")


def tool_use(name, inp):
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


def tool_result(b):
    content = b.get("content")
    if isinstance(content, list):
        content = "\n".join(c.get("text", "[image]" if c.get("type") == "image" else "") for c in content)
    block(clip(content), RED if b.get("is_error") else DIM)


def claude_event(e, state):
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


def codex_event(e, state):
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


def header(d, n):
    try:
        with open(os.path.join(d, "task.json"), encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        meta = {}
    turn = next((t for t in meta.get("turns") or [] if t.get("n") == n), {})
    agent = meta.get("agent") or "?"
    print(f"{BOLD}{BLUE}{'━' * width()}{RESET}")
    print(
        f"{BOLD}{BLUE}Task {meta.get('id') or os.path.basename(d)} · message {n} · {agent}"
        f"{' · ' + meta['model'] if meta.get('model') else ''}{RESET}"
    )
    print(f"{BOLD}{BLUE}{'━' * width()}{RESET}")
    say(turn.get("message") or "", CYAN)
    for f in turn.get("files_in") or []:
        print(f"{CYAN}  📎 {f}{RESET}")
    print()
    return agent


def follow(d, n, linger=20.0, poll=0.3):
    """Print turn n of task folder d as it is written, until the agent's process ends."""
    agent = header(d, n)
    handler = codex_event if agent == "codex" else claude_event
    out, done_file = os.path.join(d, f"turn-{n}.out"), os.path.join(d, f"turn-{n}.exit")
    state, pos, buf = {}, 0, ""
    while True:
        finished = os.path.exists(done_file)
        try:
            with open(out, encoding="utf-8", errors="replace") as f:
                f.seek(pos)
                chunk = f.read()
                pos = f.tell()
        except OSError:
            chunk = ""
        buf += chunk
        *lines, buf = buf.split("\n")
        for line in lines:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            try:
                handler(e, state)
            except Exception:  # one odd event must not stop the view
                pass
        sys.stdout.flush()
        if finished and not chunk:
            break
        time.sleep(poll)
    try:
        with open(done_file, encoding="utf-8") as f:
            code = f.read().strip()
    except OSError:
        code = "?"
    if code != "0":
        say(f"■ the agent exited with code {code}", RED)
    out_dir = os.path.join(d, "out")
    files = sorted(os.listdir(out_dir)) if os.path.isdir(out_dir) else []
    if files:
        print(f"\n{BOLD}Files for the requester (out/):{RESET}")
        for name in files:
            print(f"  {GREEN}{name}{RESET}")
    if linger > 0:
        print(f"\n{DIM}This window closes in {linger:.0f} s.{RESET}")
        sys.stdout.flush()
        time.sleep(linger)
    return 0


CAST_COLS, CAST_ROWS = 120, 40


class CastWriter:
    """stdout as an asciicast v2 file: every write becomes one output event with its time."""

    def __init__(self, path, title):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.f = open(path, "w", encoding="utf-8")
        self.t0 = time.monotonic()
        self.f.write(
            json.dumps(
                {
                    "version": 2,
                    "width": CAST_COLS,
                    "height": CAST_ROWS,
                    "timestamp": int(time.time()),
                    "title": title,
                    "env": {"TERM": "xterm-256color"},
                }
            )
            + "\n"
        )
        self.f.flush()
        self.encoding = "utf-8"

    def write(self, text):
        if text:
            self.f.write(
                json.dumps([round(time.monotonic() - self.t0, 3), "o", text.replace("\n", "\r\n")], ensure_ascii=False)
                + "\n"
            )
        return len(text)

    def flush(self):
        self.f.flush()

    def isatty(self):
        return True


def cast_path(d, n):
    return os.path.join(
        os.path.expanduser("~"),
        "Videos",
        "pcctl",
        "terminal",  # where the sandbox monitor looks
        f"{os.path.basename(os.path.normpath(d))}-turn{n}.cast",
    )


def cast(d, n, path):
    """Follow turn n into a terminal recording instead of a terminal."""
    os.environ["COLUMNS"], os.environ["LINES"] = str(CAST_COLS), str(CAST_ROWS)
    w = CastWriter(path, f"{os.path.basename(os.path.normpath(d))} · message {n}")
    real, sys.stdout = sys.stdout, w
    try:
        return follow(d, n, 0)
    finally:
        sys.stdout = real
        w.f.close()


def open_window(d, n, env=None):
    """Show turn n of the task in a window of the desktop (config task_window) and/or write it down as a terminal
    recording (config task_cast); never fails the task."""
    try:
        cfg = config.load()
        if cfg.get("task_cast"):
            subprocess.Popen(
                [config.BIN, "task-view", d, str(n), "--cast", cast_path(d, n)],
                cwd=d,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
    except Exception:
        pass
    try:
        cfg = config.load()
        if not cfg.get("task_window"):
            return None
        argv = [config.BIN, "task-view", d, str(n), "--window", "--linger", str(cfg.get("task_window_linger_s", 20))]
        if cfg.get("task_window") == "maximized":
            argv.append("--maximize")
        return subprocess.Popen(
            argv,
            cwd=d,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        return None


def window(d, n, linger, maximize):
    """A terminal window of its own (GTK 3 + VTE) that runs the view and closes when it ends. Not a terminal
    application: those (Ptyxis) start commands through systemd, which a container does not have."""
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Vte", "2.91")
    from gi.repository import GLib, Gtk, Pango, Vte

    settings = Gtk.Settings.get_default()
    if settings:
        settings.set_property("gtk-application-prefer-dark-theme", True)
    win = Gtk.Window(title=f"Agent · {os.path.basename(d)} · message {n}")
    win.set_wmclass("pcctl-task", "pcctl-task")
    win.set_default_size(1280, 800)
    term = Vte.Terminal()
    term.set_font(Pango.FontDescription(f"Monospace {config.load().get('task_window_font_pt', 13)}"))
    term.set_scrollback_lines(20000)
    term.set_cursor_blink_mode(Vte.CursorBlinkMode.OFF)
    scroll = Gtk.ScrolledWindow()
    scroll.add(term)
    win.add(scroll)
    win.connect("destroy", Gtk.main_quit)
    term.connect("child-exited", lambda *_: Gtk.main_quit())
    env = [f"{k}={v}" for k, v in os.environ.items() if k not in ("COLUMNS", "LINES")] + ["TERM=xterm-256color"]
    term.spawn_async(
        Vte.PtyFlags.DEFAULT,
        d,
        [config.BIN, "task-view", d, str(n), "--linger", str(linger)],
        env,
        GLib.SpawnFlags.DEFAULT,
        None,
        None,
        -1,
        None,
        None,
    )
    if maximize:
        win.maximize()
    win.show_all()
    Gtk.main()
    return 0


def main(argv):
    import argparse

    p = argparse.ArgumentParser(prog="pcctl task-view")
    p.add_argument("dir"), p.add_argument("n", type=int)
    p.add_argument("--linger", type=float, default=0.0)
    p.add_argument("--window", action="store_true", help="in a window of its own on the desktop")
    p.add_argument("--maximize", action="store_true")
    p.add_argument("--cast", metavar="FILE", help="write the view as a terminal recording (asciicast v2)")
    a = p.parse_args(argv)
    if a.cast:
        return cast(a.dir, a.n, a.cast)
    if a.window:
        return window(a.dir, a.n, a.linger, a.maximize)
    try:
        return follow(a.dir, a.n, a.linger)
    except KeyboardInterrupt:
        return 0
