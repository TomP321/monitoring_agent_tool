# Security

## Reporting a vulnerability

Use GitHub's private reporting: the repository's **Security** tab > **Report a vulnerability**. Do not open a
public issue for it. You get an answer within a week.

## What the sandbox protects

| | How | Source |
|---|---|---|
| The host's files | no host folder is mounted in the containers agents work in | `COMPOSE` in [`sandboxctl`](sandbox/sandboxctl) |
| One session or task from another | each has its own container, home and network; no traffic between them | [`sandbox-launcher`](sandbox/image/lib/sandboxd/launcher/containers.py) |
| The record of what agents did | a separate container copies it out through read-only mounts; its copy only grows | [`sandbox-monitor`](sandbox/image/lib/sandboxd/monitor/service.py) |
| The keys that open the sandbox | checked by the proxy and again by the gateway against SHA-256 digests; agents never see them | [`gateway/`](pcctl/gateway/README.md) |
| Docker | only the `launcher` holds the Docker socket, on a network agents cannot reach | [`sandbox-launcher`](sandbox/image/lib/sandboxd/launcher/docker.py) |
| The image | built from a list, audited for credentials and identities before every push; releases carry a build attestation | [docs/build](sandbox/docs/build/README.md) |

## What it does not protect

- **The host's kernel.** These are Docker containers: they share the kernel with the host, and agents are root
  inside them. Against code that attacks the kernel, run the sandbox in a virtual machine, or give the
  containers of tasks and sessions a sandboxed runtime (`SANDBOX_WORKER_RUNTIME=runsc` for gVisor; see
  [deploy](sandbox/docs/deploy/README.md#limits-env-then-sandboxctl-start-dir)).
- **The accounts you attach.** Agents can read the Claude and OpenAI logins they work with. Attach accounts you
  accept to lend.
- **The network.** Agents reach the whole internet. Restrict it at the host's firewall if you need to.
- **Being recorded from now on.** An agent that is root can stop its own recorder; the monitor notes the
  silence, and what happened before is already outside.

## pcctl on a desktop

pcctl gives agents the same reach as the user who installed it: the screen, the keyboard, the files. Its journal
is a record, not a lock: it lives in the user's home. Use the sandbox when the agent must not touch your machine.
