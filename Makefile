# Development tasks. `make check` is what CI runs. ruff and mypy: `pipx install ruff mypy`, or any environment
# that has them on the PATH.
SHELL_SCRIPTS = install.sh sandbox/deploy.sh sandbox/image/bin/sandbox-run sandbox/image/bin/systemd-run sandbox/image/bin/codex

.PHONY: check test test-ensure lint format types images
check: lint test

# Unit tests: no desktop and no Docker needed.
test:
	python3 -m unittest discover -s tests

# The registration in Claude Code and Codex against a throw-away HOME (both must be installed).
test-ensure:
	python3 tests/isolated_ensure_test.py "`mktemp -d`"

# Format, rules (pyproject.toml), shell scripts; sandboxctl must still parse on the Python 3.9 of macOS.
lint:
	ruff format --check .
	ruff check .
	shellcheck -S warning $(SHELL_SCRIPTS)
	python3 -c "import ast; ast.parse(open('sandbox/sandboxctl').read(), feature_version=(3, 9))"

format:
	ruff format .
	ruff check --fix .

# The packages already rewritten with types (the list is `files` under [tool.mypy] in pyproject.toml).
types:
	mypy

# Build and audit the four images locally (see sandbox/docs/build).
images:
	sandbox/sandboxctl build -t agent-sandbox:cpu --flavor all
