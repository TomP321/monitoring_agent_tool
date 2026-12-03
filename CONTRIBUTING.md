# Contributing

```
make check                 # what CI runs: lint, types, unit tests, the READMEs' links
pcctl selftest             # on a GNOME/Wayland desktop: live end-to-end checks
python3 sandbox/sandboxctl init /tmp/sbx --local --claude none --codex none --start
python3 sandbox/sandboxctl test /tmp/sbx --quick && python3 sandbox/sandboxctl remove /tmp/sbx --yes
```

- **No dependencies.** pcctl runs on the desktop's own Python 3 with PyGObject; `sandboxctl` uses only the
  standard library and must run on Python 3.9. Its sources are in [sandbox/src/sandboxctl](sandbox/src/sandboxctl).
  Run the checkout launcher as above; `make sandboxctl` builds the single-file zipapp `dist/sandboxctl`.
  Use mypy 1.18.2 for Python 3.9 type checks.
- **Style is not discussed**: `make format` (ruff) writes it, `make lint` checks it. New and rewritten code
  is fully typed and passes `mypy --strict`; `pyproject.toml` lists the files still to be rewritten.
- **One change, one commit**, with a message that says what it does. Add a line to [CHANGELOG.md](CHANGELOG.md).
- **Tests** for logic go in `tests/` and must not need a desktop or Docker.
- **READMEs** stay short: commands, tables, links to the sources. A test checks every link.
- **Nothing personal in the repository**: no key, account, host name or home path. The image audit
  (`sandboxctl audit`) refuses to push an image that carries one.

## Releasing

1. Set the version in `pcctl/__init__.py` and `VERSION` in `sandbox/src/sandboxctl/__init__.py` (a test keeps them equal),
   and give the version a section in `CHANGELOG.md`.
2. `git tag vX.Y.Z && git push origin vX.Y.Z`. The [release workflow](.github/workflows/release.yml) builds,
   audits and publishes the images, checks them, and creates the GitHub release.
