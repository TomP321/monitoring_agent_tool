# Development tasks. `make check` is what CI runs.
SHELL_SCRIPTS = install.sh sandbox/deploy.sh sandbox/image/bin/sandbox-run sandbox/image/bin/systemd-run sandbox/image/bin/codex

.PHONY: check test test-ensure lint images
check: lint test

# Unit tests: no desktop and no Docker needed.
test:
	python3 -m unittest discover -s tests

# The registration in Claude Code and Codex against a throw-away HOME (both must be installed).
test-ensure:
	python3 tests/isolated_ensure_test.py "`mktemp -d`"

# Shell scripts; sandboxctl must still parse on the Python 3.9 of macOS.
lint:
	shellcheck -S warning $(SHELL_SCRIPTS)
	python3 -c "import ast; ast.parse(open('sandbox/sandboxctl').read(), feature_version=(3, 9))"
	python3 -m compileall -q pcctl >/dev/null

# Build and audit the four images locally (see sandbox/docs/build).
images:
	sandbox/sandboxctl build -t agent-sandbox:cpu --flavor all
