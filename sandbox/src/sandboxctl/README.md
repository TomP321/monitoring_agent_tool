# sandboxctl

The standard-library CLI for building, auditing, deploying and testing a sandbox (Python 3.9+).
It reads command-line arguments, the build manifest and deployment files; it writes images, deployment files and reports.

The checkout [launcher](../../sandboxctl) and the zipapp call `__main__.entrypoint`, which calls
`cli.main`. Commands call the container engine, the templates, and the [test client](testing/README.md).

## Modules

- `__init__`: release version, shared with the image tags.
- `__main__`: exit status and broken pipe handling.
- `cli`: parser, command help and command dispatch.
- `configuration`: immutable snapshot of the invoking environment.
- `options`: typed argparse namespaces for each command.
- `common`: output, command execution, prompts and file editing.
- `manifest`: default and checkout build manifest.
- `snapshot`: installed versions, identities and Blender release metadata.
- `images`: image variants and release tags.
- `build`: build matrix and publishing after audit.
- `audit`: image contents, environment and history checks.
- `engine`: engine discovery, invocation, Compose and resource defaults.
- `deployment`: deployment settings, API key records and file operations.
- `init`: port selection and initial deployment.
- `init_settings`: merge deployment environment settings and explicit init options.
- `proxy`: proxy build context, generated Compose service and migration.
- `accounts`: login method selection and account application.
- `keys`: API key changes and proxy reload.
- `connect`: client instructions and local certificate retrieval.
- `lifecycle`: start, stop, status, logs, upgrade and removal.
- `ownership`: check and migrate persistent owners, update the runtime tmpfs, and remove inaccessible files.
- `templates`: resources embedded in the zipapp.
- `testing`: [remote checks and fixture jobs](testing/README.md).

## Settings

| Environment | Default | Meaning |
| --- | --- | --- |
| `SANDBOX_DOCKER` | first of `docker`, `podman` on PATH | Shell-split engine command prefix. |
| `SANDBOX_API_KEY` | unset | Initial/synced API key, or remote test key. |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` | unset | Account API keys offered during login selection. |

The build subprocess receives `DOCKER_BUILDKIT=1`. The environment is captured in `main`;
engine availability and remote resources are checked only when the chosen command needs them.
Deployment settings come from `.env` and defaults; explicit init options override them.
When no settings file and no hostname/local option exist, init writes only the commented `.env` template and exits 1; see the [deploy guide](../../docs/deploy/README.md).

## Formats and invariants

- `manifest.json`: pinned software versions, build switches and audit deny-list. CUDA packages must match
  the selected toolkit; try the image Ubuntu release first, then earlier releases. Hosts must support that
  toolkit version. The CUDA build shares base layers with the plain image. Multi-platform builds use one tag.
- Image tags identify the release and kind; the default build tag is `agent-sandbox`; default deployment
  uses that release's published CPU tag. An unchanged pinned release does not need pulling.
- The deployment contains `.env`, Compose YAML, nginx configuration and `secrets/accounts.env`. Key-value
  edits preserve comments and order, append new keys, and leave unrelated values in place.
- Clear API keys are kept in `secrets/api_keys` (mode 0600) and the nginx authorization map; its bind-mounted directory and file have modes 0755 and 0644,
  but the host parent `nginx/` is private (0700), allowing the proxy UID 10001 to read the mount
  even with a different host UID. The gateway
  receives digests. A launcher token is generated only if missing. `key sync` uses the environment key
  and rejects malformed names or values in the source key list before changing any of the files.
- The deployment name is the Compose project name: duplicate names would share containers and volumes.
  Local deployments use loopback and a local CA; preferred ports are 443/80, falling back from 8443/8080.
  Port probes tolerate unavailable IPv6 and unprivileged low ports. Monitor and proxy log directories are writable by UID 10001.
  On a VPS, prepare the host as root with `setup.sh`, then deploy as `riskapp` (UID/GID 10001) so the host user
  owns the files written by the image user.
- Before Compose starts, a root one-off container of the selected image checks the top-level UID/GID of
  home, tasks, workers and existing records, sessions and test-results directories. A second one-off container
  recursively changes only mismatched trees to the image user (10001:10001 in the new image), without following
  symlinks. When the runtime identity changes, stop the old services and worker containers first, so they
  cannot write more files with the previous UID. Update the old runtime tmpfs entry to match the image.
  The old root proxy is stopped before the existing certificate and local CA volumes are recursively transferred
  to UID/GID 10001. Migration backs up Compose, replaces just the proxy service, renames legacy settings,
  and removes the old configuration. The new service builds its image from `docker/nginx`; the server
  template expands `SERVER_NAME` on every container start, keeping nginx variables literal.
  The `letsencrypt` and `local_ca` volumes retain their names. Nginx and certificate logs are host mounts,
  with weekly nginx log rotation and a state file in the proxy user’s home.
  Removal attempts normal
  deletion after Compose down; on a permission error the same image deletes the remaining files as root.
- Worker memory on engines below 24 GiB is half available memory, clamped to 2–8 GiB; the count is the number
  that fits plus one, clamped to 1–6 for tasks and sessions. Above that threshold (or with no available engine),
  omit overrides. Removing or upgrading workers preserves their home volumes unless removing the deployment.
- Subscription and API-key login selections clear conflicting credentials. Selecting `none` clears both stored
  credentials for the selected agent in `secrets/accounts.env`, without deleting the agent's home volume.
  A changed Codex API key replaces the
  retained subscription login. Start/recreate the deployment before applying credentials.
- Private-host Claude Desktop connections use the stdio/HTTP bridge because cloud connectors cannot reach them.
  For a local CA, Codex receives a bundle of the local and system CAs rather than replacing public trust.
- A closed stdout pipe ends quietly; SIGPIPE retains Python's exception behavior for other connections.
- `start` repairs a proxy stuck on `key values mismatch` (an abrupt shutdown while it wrote its certificate):
  with a local CA it removes `/etc/letsencrypt/live/<SERVER_NAME>` so the proxy signs a new one with the same CA; with
  Let's Encrypt the folder holds certbot's links, so it only reports the problem.
