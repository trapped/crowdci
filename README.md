# CrowdCI

[![Verify](https://github.com/trapped/crowdci/actions/workflows/verify.yml/badge.svg)](https://github.com/trapped/crowdci/actions/workflows/verify.yml)
[Releases](https://github.com/trapped/crowdci/releases) · [Configuration](docs/configuration.md) · [Operations](docs/operations.md) · [Security](SECURITY.md)

Give spare machines work when they are idle. One always-on controller watches **trusted private GitHub repositories**. Agents offer available capacity. A matching agent runs one GitHub Actions job, removes the worker and returns to idle.

One Blood executable runs either role. There is no public webhook, cloud account or permanently registered runner to maintain. Only the controller needs the GitHub management credential.

| Where CrowdCI runs | Jobs it can offer |
| --- | --- |
| Linux ARM64, including a 64-bit Raspberry Pi | Linux ARM64 in Docker or natively |
| Linux x86-64 | Linux x64 in Docker or natively |
| Apple Silicon | Native macOS with Metal, or Linux through a local Docker VM |

The executable manages the official GitHub Actions runner. It fetches the pinned worker image or verified native archive on first use. Container jobs need a local Linux Docker Engine with API 1.47. Native jobs need a dedicated, unprivileged account and the runner's OS dependencies. See [runtime requirements](docs/operations.md#runtime).

## Run the first job

Start on one trusted machine with Docker. Download the matching [release](https://github.com/trapped/crowdci/releases/latest), verify its SHA-256 against `SHA256SUMS`, extract it and put `crowdci` on your path. Keep the notices alongside your installation.

```sh
crowdci hardware
dir="$HOME/.crowdci"
crowdci init "$dir" OWNER/PRIVATE-REPO
```

Use the repository's actual owner and name. The new private directory contains two editable configurations and a random agent token. On a desktop Docker VM, set `executor.config.socket` in `agent.json` to the absolute path of your local Unix socket. Find it with `docker context inspect --format '{{.Endpoints.docker.Host}}'` and omit the `unix://` prefix.

Create a fine-grained GitHub token restricted to the selected repository with **Actions read** for [job discovery](https://docs.github.com/en/rest/actions/workflow-jobs) and **Administration write** for [just-in-time registration](https://docs.github.com/en/rest/actions/self-hosted-runners). Store it in `$dir/github.token` with mode `0600`. For example, in Bash on the controller machine, enter it at the hidden prompt.

```bash
(umask 077; set -C; read -rs -p 'GitHub token ' pat && printf '%s\n' "$pat" > "$dir/github.token")
crowdci doctor "$dir/controller.json"
crowdci run "$dir/controller.json"
```

In a second terminal, check the device's pool matches and start the agent.

```sh
dir="$HOME/.crowdci"
crowdci doctor "$dir/agent.json"
crowdci run "$dir/agent.json"
```

Use the label printed by `init` in a workflow in the **private** repository. The following example targets an ARM64 worker. On x64, use `crowdci-x64`.

```yaml
name: Spare machine check
on: workflow_dispatch
permissions: {}
jobs:
  smoke:
    runs-on: crowdci-arm64
    timeout-minutes: 5
    steps:
      - run: uname -sm
```

After the agent stays under the load threshold for a minute, it can accept work. The controller checks GitHub once a minute by default. Inspect `crowdci status "$dir/controller.json"` for recent polls, hardware, pool matches and active leases.

## Grow the pool

Give each device a distinct token and an allowed set of pools on the [controller](examples/controller.json). Follow the [enrollment steps](docs/operations.md#add-a-device) to transfer that key privately and set up a secure connection. With a loopback SSH forward in place, run these commands on the spare device.

```sh
dir="$HOME/.crowdci"
crowdci join "$dir" http://127.0.0.1:8787 < device.token
crowdci doctor "$dir/agent.json"
crowdci run "$dir/agent.json"
```

`join` defaults to a [plain Docker agent](examples/agent.json). Use `--socket PATH` for a custom socket. To opt in to a [privileged Docker builder](examples/builder.json), add `--builder`. For [native jobs](examples/metal.json), use `--dedicated-native` from an isolated account. Each agent advertises the hardware that is actually available to its executor.

The controller considers the whole queue. If a general job and a Metal job are waiting, it can send the general job to another compatible Mac and keep the only eligible GPU available for Metal. Use `crowdci pause CONFIG` before maintenance. Existing jobs drain. Use `crowdci resume CONFIG` to accept work again.

GitHub assigns the final job using labels. Keep **all** code that could run on a worker trusted. Native jobs run with the service account's privileges. Docker builds explicitly enable a privileged sidecar. Read the [trust boundaries](SECURITY.md) before enabling either.

## Develop

Install Python 3.9+, Git, curl, Make and a native C toolchain with Clang. Use Xcode Command Line Tools on macOS, or Clang, build-essential, binutils and CA certificates on Ubuntu.

```sh
make setup
make check
make ci
```

`make setup` verifies the pinned tools, fetches locked Blood dependencies and installs this checkout's Git hooks. `make check` runs type, ownership, lint, policy, unit and executable acceptance checks. `make ci` adds a history scan, guarded tests, optimized build, release inspection and packaging. This public repository uses only GitHub-hosted CI. See [development and cleanup](docs/operations.md#development).
