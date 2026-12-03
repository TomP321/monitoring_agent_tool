# Legacy deployment fixtures

Generated from the pre-package `sandbox/sandboxctl` in Stage 1, using Python 3 and
`SANDBOX_DOCKER=/bin/false` (no Docker). Common arguments:

```
init DIR --name fixture --tz UTC --domain example.org --email a@example.org --claude none --codex none --no-start
```

The cases add no flags (`public`), `--local --https-port 9443 --http-port 9080`
(`local`), `--cuda --headless` (`cuda`), `--gpu` (`gpu`) or `--gpu` with a
fake engine reporting `nvidia.com/gpu=all` for `info` (`cdi`).
Only deterministic settings and configuration files are stored here; key files
and their permissions are checked separately.
