# Security

Use CrowdCI only for private repositories whose workflow authors, code, dependencies and jobs you trust. Start with disposable dedicated devices. A CI job executes code. A compromised worker can access its network, attempt persistence and use any workflow credentials provided to it.

## Trust boundaries

- **GitHub decides which matching job a registered runner receives.** A scan, label, event filter or just-in-time registration cannot bind it to a specific job. Work can arrive between discovery and assignment. Never mix untrusted workflows, forks or generic self-hosted selectors with these pools. Keep [GitHub's self-hosted runner security guidance](https://docs.github.com/en/actions/reference/security/secure-use) in mind.
- The controller checks private visibility on every scan and before each registration. It requires the GitHub management token and per-device secrets. The agent receives one device secret and temporary runner configuration. Neither process needs a public endpoint. A workflow's own `GITHUB_TOKEN` and repository secrets remain subject to its GitHub permissions.
- An enrolled agent is trusted to describe its resources and perform cleanup. A stolen agent key can request workers for its allowed pools. Use separate credentials per installation. All pools can serve all allowlisted repositories with matching jobs. Run separate controllers for separate trust domains.
- The Docker socket grants powerful host access to the agent. The worker never mounts that socket. A plain worker runs as root in its container. Docker builds opt into a privileged sidecar with an unauthenticated daemon on a per-job bridge. Anyone who can reach that daemon can control it. Treat the host, other local containers and attached networks as part of the trust boundary.
- A native job has the privileges of the agent account, including access to that account's files and enrollment credential. A clean workspace and a limited child environment do not sandbox the job. Keep controller files, personal documents, keychains, SSH agents and administrative access off that account. Reimage the device if persistence is suspected.

## Deployment controls

- Keep the controller bound to loopback. Use private SSH forwards or a trusted TLS proxy. `behind_proxy` opens an unencrypted listener and requires independent network isolation. Never forward it directly from the internet. Redact request headers and bodies from proxy logs.
- Create enrollment keys with `crowdci keygen`. Restrict token files to their owners. Use the narrowest GitHub repository selection, set an expiry and rotate credentials before it passes. Keep credentials and durable state out of Git, CI artifacts and general-purpose backups.
- Restrict network access from CI machines to what builds require. Containers and native jobs have outbound access by default. Per-job bridges alone do not prevent reaching local services. Do not mount home directories or administrative sockets into jobs.
- Keep Docker, the host and the CrowdCI release up to date. Images are selected by digest. Native runner archives are verified before extraction. A digest identifies content and does not guarantee its safety.
- CrowdCI persists resource identities and cleanup receipts. The controller does not journal the JIT credential. During execution, Docker administrators can inspect worker environment variables and the official runner can write its own files. Do not publish Docker inspect output, memory dumps, state directories or raw job logs.

## Incident response

Pause both sides, stop new workflows and isolate the device. Revoke compromised credentials and cancel affected jobs in GitHub. Verify runner names and IDs against the controller journal. Inspect the machine before re-enabling it. [Recovery procedures](docs/operations.md#recovery) explain how interrupted work is handled.

For a suspected vulnerability, use private vulnerability reporting on this repository's Security tab when available. Send a minimal, redacted reproduction. Never put credentials or private logs in public issues.
