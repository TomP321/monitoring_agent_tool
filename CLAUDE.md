# Golden rules

Operating rules for the code of this repository. Not general advice: invariants that every package here
**must** respect. `AGENTS.md` is the same file.

> **Infrastructure** (the image, the Compose template, the install and deploy scripts): see
> [`sandbox/docs/build`](sandbox/docs/build/README.md), [`sandbox/docs/deploy`](sandbox/docs/deploy/README.md) and
> [`scripts`](scripts/README.md).
> This file is about the Python code.

> **The reason behind most rules**: two kinds of program live here. Short ones that start on every tool call of
> an agent (`pcctl hook`, `pcctl mcp`) and must start fast; long ones that run unattended for weeks (`pcctld`,
> the gateway, the launcher, the monitor) and must never die on bad input. And all of it is read through
> interfaces that old data and other programs depend on: the journal, the session folders, the MCP tools.

---

## 1. Layout

```
pcctl/                       the desktop tool: daemon, MCP server, journal, panel (Python 3.12+, PyGObject)
sandbox/src/sandboxctl/      the command that builds, deploys and tests a sandbox (Python 3.9+, standard library)
sandbox/image/lib/sandboxd/  the programs that run inside the image: session, launcher, monitor (Python 3.12+)
sandbox/image/bin/           launchers of a few lines for the programs above, and the shell scripts
scripts/                     install.sh (pcctl on a desktop), setup.sh and deploy.sh (a sandbox on a VPS)
tests/                       unittest, one file per package or concern; golden files in tests/golden/
docs/, sandbox/docs/         guides; every package also has its own README.md (§7)
```

1. **One package per program family, one module per responsibility.** No `helpers.py` or `utils.py` that mixes
   unrelated logic: what several modules share lives in one neutral module (`common.py`) with no logic of the
   domain in it, and it imports from no sibling.
2. **A module that grows past ~300 lines becomes a subpackage** whose `__init__.py` re-exports the names
   others import.
3. **No dependency cycles.** If two modules need the same thing, it moves to the neutral module.
4. **No loose scripts.** A program is a module with a `main()`; what `sandbox/image/bin/` and `bin/` hold are
   launchers that import it.

## 2. State and behaviour

1. **State is a typed value, behaviour is a function.** A record is a `dataclass` (frozen when it is a value),
   a kind or a state is an `Enum`, a path is a `pathlib.Path`. Dictionaries cross the boundary only as JSON on
   the wire and on disk.
2. **No class whose job is to group functions.** No mixin chains, no `Manager`, no wrapper around a program.
   Functions at module level take the state they work on as their first argument. A class is right for a
   value, and where the standard library asks for one (an HTTP request handler, a thread).
3. **No module-level mutable state and nothing done at import.** Importing a module opens no file, reads no
   environment variable, starts nothing. A program's settings are read once, in `main()`, into a frozen
   dataclass defined in `configuration.py`, and passed down.
4. **Every function is annotated** and the package passes `mypy --strict`.

## 3. Imports

1. **Heavy or optional modules are imported inside the function that uses them**: `gi` and its repositories,
   `ssl`, `http.server`, `subprocess`-heavy helpers on the path of `pcctl hook`. The top of a module holds the
   standard library it always needs, its own package, and names used only in annotations.
2. The measure is the start time of `pcctl hook`, which runs on every tool call: a change that makes it import
   more is a regression. `pcctl mcp` starts once per agent session: it may import what another rule asks for
   (`dataclasses`, `pathlib`), never a heavy or optional module (`gi`, `ssl`, `http.server`).

## 4. Errors

1. **A long-running program never dies on input it did not expect.** A malformed line, a file that vanished, a
   client that hung up: handled where it happens, logged in one sentence, and the loop goes on. A bare
   `except Exception` is allowed exactly there, with the reason in a one-line comment when it is not obvious.
2. **A command ends through one exception type** (`CliError`) caught in `main()`, which prints
   `<program>: <message>` and returns 1. No `sys.exit` below `main()`.
3. **A hook never fails the agent's tool call.** Whatever goes wrong inside `pcctl hook`, the agent goes on.
4. **Log and error messages**: one sentence, the fact and what identifies it.
   `launcher: t-20261202-151937-8196: worker not ready after 120 s`, not `something went wrong`.

## 5. Interfaces that do not change

Changing any of these is a breaking change, never a refactor: the activity journal's lines; the daemon's
socket protocol; the MCP tools (names, schemas, descriptions, instruction texts, result shapes); the task
folders and the texts the `task` tool returns; the session folders; the monitor's and launcher's HTTP
endpoints; the files `sandboxctl init` writes; every command line and its output. Tests hold them with golden
files under `tests/golden/`. A rewrite proves it changed none of them.

## 6. Dependencies

None. `pcctl` runs on the desktop's Python with PyGObject, `sandboxctl` on the standard library of Python 3.9,
`sandboxd` on what the image has. A new dependency is not added to solve a problem the standard library solves
in thirty lines.

## 7. Documentation: a README per package, always aligned

Every package (`pcctl/`, `sandbox/src/sandboxctl/`, `sandbox/image/lib/sandboxd/` and their subpackages with
more than three modules) **has its own `README.md`**, created in the commit that creates the package and
updated **in the same commit** as every substantial change.

What it holds: what the package does, its input and output, in two lines; who calls it and what it calls; its
modules, one line each; its settings (environment variables with default and meaning); the formats it reads
and writes; the invariants and the decisions that the code cannot show (a lock and the race it closes, a
fallback, an order that matters).

Substantial, so the README changes: a new module or program, a changed format or protocol, a new setting or a
changed default, a new invariant. Not substantial: a bug fix that changes no contract, an internal refactor,
tests, type hints.

**The long explanation lives in the README, not in the code** (§9). A commit message is lost; the README
stays, so it must not lie.

## 8. Naming: no leading underscore

**No `_` in front of functions, variables, parameters, attributes or constants**, the bare `_` included: a
value that is not used gets a real name (`unused_index`). What is not public lives in a module that is not
exported; the prefix adds nothing. Exceptions: dunders, and names another library defines that way.

Names are English, `snake_case` for functions and variables, `UPPER_SNAKE` for constants, `PascalCase` for
classes. They say what the thing holds or does: no empty words (`data`, `info`, `helper`, `manager`, `temp`),
no invented abbreviations (`worker_idle_seconds`, not `wrk_idle`).

## 9. Comments: few, one line each

1. **At most one comment line every ~10 lines of code, and every comment is one line.** No comment block, no
   paragraph that goes on underneath. If a function needs fifteen lines of explanation, the function is the
   problem: split it or rename its symbols.
2. **A comment says why, never what.** `# the proxy closes idle connections: retry once`, not
   `# increment the counter`. No comment that restates the line below it.
3. **Module docstring: one line** saying what the file is. `"""The launcher's HTTP API."""`
4. **Function docstring**: one line of description, then `Args:` with one line per argument and `Returns:` with
   one line, when the signature does not already say it. No history of the decision, no description of the
   algorithm.
5. **Name the real things**: the function, the field, the environment variable, the file. `# stop() takes the
   lock: call make_room() before acquiring it`, not `# avoid the deadlock`. If the reader cannot search the
   word in the repository, the comment does not help.
6. **No numbers, benchmarks or limits of the infrastructure in a comment.** They age: they go in the README.
7. **No commented-out code, no banners or separators** (`# ----`), **no `TODO` without the condition that
   closes it** (`# TODO: drop when the launcher of 1.3 is gone`).
8. **The same budget in configuration files** (the Compose template, workflows, `pyproject.toml`): a comment
   only where the value does not explain itself.
9. **What is deleted from a comment is not lost**: if it is useful it goes into the package's README in the
   same commit.
10. No slang, no jokes, no emoji, in code, comments, logs, READMEs and commits.

## 10. Tools

```
make format     ruff format, ruff check --fix
make check      what CI runs: lint, types, tests
```

`pyproject.toml` holds the rule set and the list of files not yet rewritten to these rules. A file leaves that
list when it passes the full rule set, `mypy --strict`, and the tests of `tests/test_rules.py`, which check
§8 and §9 mechanically. Tests are `unittest`, and need no Docker, network or desktop.

## 11. Summary of invariants

- **Layout**: one package per program family, one module per responsibility, subpackage past ~300 lines, no
  cycles, launchers of a few lines (§1).
- **State and behaviour**: dataclasses, enums, `Path`; free functions; no grouping classes; nothing at import;
  settings read once in `main()` into a frozen dataclass; fully typed (§2).
- **Imports**: heavy and optional ones inside the function (§3).
- **Errors**: daemons never die on bad input; commands end through `CliError`; hooks never fail the agent;
  messages are one sentence with what identifies the fact (§4).
- **Interfaces**: journal, protocols, MCP tools, folders, endpoints, files and outputs do not change; golden
  files hold them (§5).
- **Dependencies**: none (§6).
- **Documentation**: a README per package, updated in the same commit as every substantial change; the long
  explanation lives there (§7).
- **Naming**: no leading underscore; precise English names (§8).
- **Comments**: at most one line every ~10, one line each, the why and not the what; one-line module
  docstring; function docstring with description, `Args:`, `Returns:` (§9).
- **Tools**: `make check` green; a file leaves the ledger of `pyproject.toml` only when it passes everything
  (§10).
