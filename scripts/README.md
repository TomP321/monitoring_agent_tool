# Scripts

Each is a release file: `curl -fsSLO https://github.com/TomP321/monitoring_agent_tool/releases/latest/download/NAME`.

| Script | Where, as whom | What it does |
|---|---|---|
| [`install.sh`](install.sh) | a GNOME/Wayland desktop, as you | gets pcctl's sources into `~/.local/share/pcctl`, runs `pcctl ensure`; again to update |
| [`setup.sh`](setup.sh) | your computer (`root@VPS`) or a Debian or Ubuntu VPS as root, once | packages, Docker, user and group `riskapp` (UID/GID 10001), in the docker group with root's SSH keys, ufw open to SSH, 80 and 443 (`--no-firewall` to skip) |
| [`deploy.sh`](deploy.sh) | your computer (`riskapp@VPS`) or the VPS as `riskapp` | creates `.env` on the first run; after configuration, `sandboxctl init --start` (or `start` for an existing deployment), then checks and a summary; exit 1 when a check failed |

Prepare the host once with `bash setup.sh root@VPS`, then run
`bash deploy.sh riskapp@VPS` once. On the VPS, edit `~/sandbox/.env` (set `SERVER_NAME` and
`CERTBOT_EMAIL`, or set `NGINX_USE_LOCAL_CA=1` with a private host name or IP address), then run the same
command again. As `riskapp` on the VPS, `bash deploy.sh` has the same two-step flow. The scripts never call
each other; `deploy.sh` refuses root. The shared UID/GID 10001 lets `riskapp` manage the files the
containers’ `agent` user writes. Setup refuses an existing conflicting account instead of changing it.

`deploy.sh` checks: user (UID 10001, otherwise a warning), Docker reachable, `sandboxctl` present, init and start, HTTPS on loopback and the configured `SERVER_NAME` and `HTTPS_PORT` (the latter is a warning if DNS is not ready), the
containers' health, `sandboxctl test --quick` (`--no-test` to skip; its output in `DIR/deploy-test.log`).

Options: `bash deploy.sh --help`, `bash setup.sh --help`. The sandbox's own commands: [sandbox](../sandbox/README.md).
