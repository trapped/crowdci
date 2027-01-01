# Operating CrowdCI

## Runtime

Use the release matching the machine running the executable. CI builds on Ubuntu 24.04 (ARM64 and x86-64) and macOS 15 (Apple Silicon). Linux requires a compatible glibc. The controller needs a system CA bundle, local durable storage, accurate time and HTTPS access to GitHub. It can run without Docker.

Docker agents talk directly to a local Unix socket. They check the worker platform and require CPU quota, memory, swap and PID limit support. They pull missing images by digest and refuse to start a worker when its creation returns a Docker warning. No Docker CLI is required on the agent. Native agents use `/usr/bin/tar`, the host shell and the [official runner's dependencies](https://github.com/actions/runner/blob/main/docs/start/envlinux.md). macOS uses the system Metal and CoreGraphics frameworks and `vm_stat`. No Python, Blood installation or separate CrowdCI service binary is required at runtime.

The worker version is pinned in `src/native.blood` and image digests in `src/docker_api.blood`. Keep the installation current with [GitHub runner releases](https://github.com/actions/runner/releases). Treat an outdated or unsupported runner as an operational fault.

## Add a device

1. On the controller, run `crowdci keygen /etc/crowdci/desktop.token` as the service account. Add the device ID, corresponding path, priority and permitted pool labels to `agents`. Generate a separate key for every device. Never clone the state directory.
2. Transfer **only that device's token** over an authenticated channel to the agent account. Protect both copies with mode `0600` and check their ownership. The GitHub token stays on the controller.
3. Validate the controller with `crowdci check /etc/crowdci/controller.json`. Pause, drain, restart with the updated configuration, then resume. Verify `crowdci health /etc/crowdci/controller.json` after the first complete scan.
4. Use a private HTTPS endpoint with a trusted certificate or an SSH tunnel to the controller's loopback socket. An example tunnel command is shown below. Limit the SSH account to the required forwarding destination and verify its host key.

```sh
ssh -NT -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 \
  -o ServerAliveCountMax=3 -L 127.0.0.1:8787:127.0.0.1:8787 tunnel@controller.example.org
```

Keep the tunnel supervised for unattended operation. On the device, choose a **new absolute directory** and redirect the enrollment key into `join`. Use the verified HTTPS origin in place of the loopback address if you have a TLS proxy.

```sh
dir="$HOME/.crowdci"
crowdci hardware
crowdci join "$dir" http://127.0.0.1:8787 < device.token
crowdci doctor "$dir/agent.json"
```

`join` authenticates before writing the private directory, agent configuration and key. It refuses to read a credential from a terminal or overwrite an existing installation. A secure transfer command can also pipe the key directly into `join`. Remove any temporary transfer copy after verification. Never pass a token as a command argument.

The default is a single Docker worker with 1.5 CPUs and 2 GiB. Use `--socket PATH` for a different Unix socket and `--builder` to allow a privileged builder with the same additional limits. Use `--dedicated-native` alone for a dedicated non-root native account. Newly joined Macs wait for five minutes without input. Review [the idle thresholds and executor budget](configuration.md#agents) in `agent.json` for your device.

`doctor` obtains a read-only pool assessment and prepares the worker runtime. Neither command starts a service or requests a JIT worker. Use `crowdci pause "$dir/agent.json"` before first startup to observe registration without accepting work. Start the service with `crowdci run "$dir/agent.json"`. Resume when ready.

## Services

Linux systemd examples are available for the [controller](../examples/crowdci-controller.service) and [agent](../examples/crowdci-agent.service). Install the binary in `/usr/local/bin` and create separate non-login users and groups named `crowdci-controller` and `crowdci-agent` as needed. Place configuration under `/etc/crowdci` and give each account access only to its own files. If both run on one host, give the two accounts separate copies of the enrollment key with separate paths. Only the Docker agent needs access to its Docker socket. Membership in the Docker group gives host-level control.

Copy each required unit to `/etc/systemd/system`, then run the corresponding commands as an administrator.

```sh
systemctl daemon-reload
systemctl enable --now crowdci-controller.service
systemctl enable --now crowdci-agent.service
```

For macOS, install the [LaunchAgent](../examples/crowdci-agent.plist) as `~/Library/LaunchAgents/io.crowdci.agent.plist` in a dedicated account. Match the configuration and executable paths in the plist, create a private writable state directory, and check the file with `plutil -lint`. From that account's logged-in session, run `launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/io.crowdci.agent.plist"`. A LaunchAgent needs an active login session. Test input-idle detection in that session.

Keep the supervisor stop timeout above the agent's job limit plus cleanup time. The examples allow 38 minutes for the default 35-minute budget. Set a shorter workflow timeout so GitHub can cancel cleanly.

## Check the fleet

Run CLI commands as the service account on the machine that owns the state directory.

| Command | What it checks |
| --- | --- |
| `crowdci check CONFIG` | Configuration only, no network |
| `crowdci doctor CONFIG` | Controller token, private visibility and read access, or agent authorization, capability matches and runtime preparation. Stop a running agent before using doctor on its directory |
| `crowdci health CONFIG` | Held service lock and recent progress. All controller sources must be fresh. Paused is a valid state |
| `crowdci status CONFIG` | Latest JSON snapshot, including Unix timestamps. Available after shutdown for diagnosis |
| `crowdci pause CONFIG` | Persist a local drain flag. The current job can finish |
| `crowdci resume CONFIG` | Remove the local drain flag |

A stalled queue can indicate an incompatible pool, a blocked generic selector, a sleeping machine or a stale scan. Check `blocked_pools`, `fresh_sources`, each agent's `recently_polled`, `busy`, `overdue`, `pools` and `offer.availability`. Check the agent's `operation` and service stderr for local failures. HTTP `GET /healthz` is a liveness check only. No fleet inventory is exposed without local file access.

Each idle scan costs three API requests per repository plus pages for active jobs. A scan rejects more than 100 workflows per active status, 1,000 jobs per run or 40 job-list pages per repository. If the limit is reached, narrow the list or wait for demand to fall. Allow room in the [GitHub REST API budget](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api) for other clients. Rate-limit responses clear candidates and apply a cooldown.

## Recovery

The controller records a reservation before requesting a registration. It persists the runner ID before returning a JIT configuration. The agent records assignment before starting work, then records cleanup before sending its receipt. A lost response cannot replay the JIT credential. Restart with the same configuration, key, machine, storage and Docker daemon.

- **Interrupted Docker job** — cleanup inspects the exact container, volume and network names and requires both ownership labels. A daemon switch, corrupt journal or conflicting object stops progress. Restore the original installation or resolve the conflict after inspecting the exact IDs. Avoid global prune commands.
- **Interrupted native job** — if `native-active.json` exists, the agent cannot prove the process tree exited. Stop the agent, confirm the runner and descendants have stopped or reboot the dedicated machine, and check the matching job on GitHub. Only then remove that marker from the agent state directory and restart. Keep `worker.json` intact.
- **Lost device** — pause the controller. An overdue lease never returns automatically. Isolate the device and revoke its credential. Verify and remove only its recorded runner on GitHub. Restore the original private state on the recovered device to complete cleanup. If that is impossible, stop both services, preserve both journals and reconcile the exact reservation manually only after proving the old worker cannot return. Never restore an older live journal over a newer one.
- **Changing credentials or devices** — drain before changing IDs, keys, paths, engines or repository membership. Rotate both copies of a device key together. Restart the affected services and verify health. Keep a second copy of the previous release for rollback.

For updates, pause the controller, wait for `busy` to be false on all agents, stop agents and then the controller. Back up the private state, verify release checksums and replace the executables. Start the controller first, then agents. Check health, resume and run a small trusted job. Revert to the previous verified binary on a startup failure if the journal format is compatible.

## Development

`make setup` installs Blood 0.0.30, Gitleaks 8.30.1 and actionlint 1.7.12 under `.cache` using the release hashes in `scripts/tools.py`. It uses a dedicated Blood dependency and object cache under `~/.cache/crowdci/blood-0.0.30`. The project hooks require a GitHub no-reply address for public commits. Configure it from your [GitHub email settings](https://github.com/settings/emails) with `git config --local user.email ADDRESS`. Review a pre-existing `core.hooksPath` before setup. PR checks use the submitted head commit and its complete ancestry. The protected branch requires that commit to be current with `main`. GitHub generates separate temporary merge metadata using account settings. Review your GitHub profile and email privacy before opening a pull request.

- `make check` runs development checks and CLI tests on loopback with temporary state. No GitHub token or live Docker daemon is needed.
- `make ci` from a committed checkout adds the Git history audit, guarded tests, optimized binary and archive. Public CI additionally smoke-tests the Linux container image. Only the exact binary and upstream notices enter release archives.
- `DRY_RUN=1 make clean` previews removal of `.build`, `.blood/build`, `dist` and project Python bytecode. `make clean` applies it.
- `DRY_RUN=1 make prune` also previews removal of the three local tool directories and the dedicated Blood cache above. `make prune` applies it. Other CrowdCI checkouts using that cache need `make setup` again. Git hooks stay installed. Global tools, other Blood caches, Docker images, credentials, service state and Git data are preserved.
