# Development tasks. `make check` is what CI runs. ruff and mypy: `pipx install ruff; pipx install mypy==1.18.2`, or any environment
# that has them on the PATH.
SHELL_SCRIPTS = scripts/install.sh scripts/setup.sh scripts/deploy.sh sandbox/image/bin/sandbox-run sandbox/image/bin/systemd-run sandbox/image/bin/codex

.PHONY: check test test-ensure lint format types images sandboxctl
check: lint types test

# Unit tests: no desktop and no Docker needed.
test: sandboxctl
	python3 -m unittest discover -s tests

# The registration in Claude Code and Codex against a throw-away HOME (both must be installed).
test-ensure:
	python3 tests/isolated_ensure_test.py "`mktemp -d`"

# Format, rules (pyproject.toml), shell scripts; sandboxctl must still parse on the Python 3.9 of macOS.
lint:
	ruff format --check .
	ruff check .
	shellcheck -S warning $(SHELL_SCRIPTS)
	python3 -c "import ast; from pathlib import Path; [ast.parse(p.read_text(), filename=str(p), feature_version=(3, 9)) for p in [Path('sandbox/sandboxctl'), *Path('sandbox/src').rglob('*.py')]]"

format:
	ruff format .
	ruff check --fix .

# mypy 1.18 supports Python 3.9. Newer versions may only support 3.10+; use MYPY_PYTHON=3.10
# for a local fallback when an older mypy is unavailable. CI always checks 3.9.
MYPY_PYTHON ?= 3.9
types:
	mypy --strict --python-version $(MYPY_PYTHON) sandbox/src/sandboxctl
	mypy --strict --python-version 3.12 sandbox/image/lib/sandboxd
	mypy --strict --python-version 3.12 --follow-imports=silent \
		pcctl/activity.py pcctl/agent.py pcctl/agents pcctl/client.py pcctl/configuration.py \
		pcctl/configuration_values.py pcctl/hook.py pcctl/journal pcctl/keys.py pcctl/shell.py pcctl/videos.py \
		pcctl/mcp pcctl/gateway pcctl/tasks pcctl/taskview pcctl/sessionlog

# Package the sources and resources, not caches, as an executable standard-library zipapp.
sandboxctl:
	mkdir -p dist
	python3 -c "import zipapp; zipapp.create_archive('sandbox/src', 'dist/sandboxctl', interpreter='/usr/bin/env python3', main='sandboxctl.__main__:entrypoint', filter=lambda p: '__pycache__' not in p.parts and p.suffix != '.pyc')"

# Build and audit the four images locally (see sandbox/docs/build).
images:
	sandbox/sandboxctl build -t agent-sandbox:cpu --flavor all
