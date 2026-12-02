# On a Mac with Apple Silicon

[Back to the quick start](../../README.md) · [all the guides](../README.md)

`:cpu` and `:cpu-headless` are also built for `linux/arm64`, so Docker Desktop on an M1 – M5 Mac runs them
natively (no Rosetta, no emulation). They are the same images, with these differences:

- Blender is Ubuntu's package (5.0) instead of the 5.3 build from blender.org, which exists for x86-64 only;
- Docker on macOS does not give containers the Mac's GPU: the desktop and 3D are drawn by the CPU (see
  [Without a graphics card](../images/README.md#without-a-graphics-card)), and the screen recordings use software encoders;
- the CUDA images do not exist for the Mac.

On the Mac:

1. Install **Docker Desktop** for Apple silicon and start it; in *Settings > Resources* give it memory (8 GB
   or more). `init` sizes the containers of tasks and sessions on what Docker has.
2. Follow the [quick start](../../README.md): download `sandboxctl`, `python3 sandboxctl init ~/sandbox
   --local`, `python3 sandboxctl connect ~/sandbox --show`, `python3 sandboxctl test ~/sandbox --quick`.
   `python3` comes with the Xcode command line tools (`xcode-select --install`). If port 443 is refused, add
   `--https-port 8443` to `init`.
3. **Claude Code**: paste the `claude mcp add ...` line that `connect` prints and start it as
   `NODE_EXTRA_CA_CERTS=~/sandbox/local-ca.pem claude`.
4. **Claude Desktop** (the app): its *custom connectors* are reached from Anthropic's cloud, which cannot see
   `localhost`; a sandbox on the Mac (or on a private network) goes into its configuration file instead,
   through `mcp-remote`, a bridge that needs Node.js (`brew install node`). *Settings > Developer > Edit
   Config* opens `~/Library/Application Support/Claude/claude_desktop_config.json`; put the block `connect`
   prints under `"mcpServers"`, with the full path of `npx` (`which npx`: the app does not see Homebrew's
   PATH), and restart the app. The same block works for a sandbox on a public domain (without
   `NODE_EXTRA_CA_CERTS`): custom connectors log in with OAuth, not with the sandbox's API key.

```json
{
  "mcpServers": {
    "sandbox": {
      "command": "/opt/homebrew/bin/npx",
      "args": ["-y", "mcp-remote@0.16.6", "https://localhost/mcp", "--header", "Authorization:${SANDBOX_AUTH}"],
      "env": {
        "SANDBOX_AUTH": "Bearer <key>",
        "NODE_EXTRA_CA_CERTS": "/Users/<you>/sandbox/local-ca.pem"
      }
    }
  }
}
```
