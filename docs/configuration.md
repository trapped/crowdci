# Configuration

CrowdCI reads one UTF-8 JSON file, at most 256 KiB. Choose either `{"role":"controller","config":{…}}` or `{"role":"agent","config":{…}}`. Unknown fields, duplicate keys, type mismatches and invalid combinations fail before services start. Use `crowdci check FILE` to validate a file offline. Use `doctor` to check external dependencies.

Use absolute paths with no trailing slash, `..`, repeated slash or `.` components. State directories are private (`0700`). Use a separate directory per service on a durable local filesystem with file locking. Secret files must be single-link regular files restricted to their owner (`0600`). Keep credentials and the Docker socket outside the writable state directory. Keep their parent directories under administrative control. Configuration changes require restarting the corresponding service.

## Controller

See [controller.json](../examples/controller.json). Names and paths are examples. Remove unused pools and identities together.

| Key | Value |
| --- | --- |
| `state` | Controller journal, state lock, pause flag and local status |
| `github_token_file` | Path to the repository management token |
| `repositories` | 1–20 unique private `owner/name` pairs on GitHub.com |
| `pools` | 1–32 unique pool definitions, each assigned to at least one node |
| `agents` | 1–128 enrolled nodes. Each has `id`, distinct `token_file`, nonempty `pools` and optional `priority` from 0 to 10000 (default 100) |
| `poll_seconds` | 60 by default, 10–300 and at least three times the repository count |
| `timeout_minutes` | 35 by default, 1–180. Includes worker startup |
| `port` | 8787 by default. Listens on IPv4 loopback |
| `behind_proxy` | False by default. True binds **all IPv4 interfaces over plain HTTP**. Use only inside a private proxy network with external access blocked |

An agent token contains 32 random bytes encoded as 64 lowercase hexadecimal characters. Generate one per installation with `crowdci keygen NEW_FILE`. The token determines identity and allowed pools on the controller. No agent can add a repository or a pool to this configuration.

## Pools

A pool has a unique custom `label`, `platform`, `mode` and optional `requires_hw`. Labels are compared case-insensitively. Use a short alphanumeric name with optional dashes, underscores and dots. Standard OS, architecture, hosted-runner and GPU labels are reserved.

| Platform | Modes | Accelerator choices |
| --- | --- | --- |
| `linux/amd64` and `linux/arm64` | `plain` or `docker` | `none` or `nvidia` |
| `linux/amd64` and `linux/arm64` | `native` | `none`, `gpu`, `amd` or `nvidia` |
| `macos/arm64` | `native` | `none`, `gpu` or `metal` |

`plain` starts a disposable runner container. `docker` additionally starts a privileged Docker-in-Docker sidecar on a per-job bridge. `native` extracts the verified official runner to a fresh directory under the agent account. A Docker executor can only offer its Docker daemon's platform. Apple hardware behind a Linux VM cannot advertise Metal to a Linux job.

All resource minimums default to zero. Sizes ending in `_mb` are **MiB**. A Docker pool cannot request more than the maximum supported runner budget. macOS reports its default Metal device, so a Mac pool can request at most one GPU.

| `requires_hw` key | Admission test |
| --- | --- |
| `cpu_millis` | 1000 per logical CPU, capped by the runner's configured limit in Docker |
| `memory_mb` | Available host memory and the runner's own container budget must both meet this minimum |
| `disk_mb` | Free space on the agent's selected volume |
| `accelerator` | Defaults to `none`. Other choices require visible graphics hardware |
| `gpu_count` | At least one for accelerator jobs, up to 64. Requires `accelerator` |
| `metal_working_set_mb` | Minimum recommended Metal working set. Requires `accelerator: "metal"` |

For example, reserve a label for jobs requiring two NVIDIA devices and a larger runner.

```json
{
  "label": "compute-pair",
  "platform": "linux/amd64",
  "mode": "plain",
  "requires_hw": {
    "cpu_millis": 4000,
    "memory_mb": 8192,
    "disk_mb": 32768,
    "accelerator": "nvidia",
    "gpu_count": 2
  }
}
```

An eligible runner advertises `self-hosted`, `Linux` or `macOS`, `X64` or `ARM64`, the pool label and the pool's accelerator labels. A workflow must request exactly one custom selector. For example, `runs-on: [self-hosted, macOS, ARM64, lab-metal, metal]` selects the sample Metal pool. Different resource profiles need different pool labels. Ad hoc numeric labels cannot increase the configured budget.

## Agents

See [plain](../examples/agent.json), [builder](../examples/builder.json) and [Metal](../examples/metal.json).

| Key | Value |
| --- | --- |
| `state` | Agent journal and native work root |
| `token_file` | The private key file for this agent |
| `controller` | Bare HTTPS origin with optional port or `http://127.0.0.1:PORT`. No userinfo, path or query |
| `executor` | Tagged Docker or native configuration |
| `poll_seconds` | Agent heartbeat every 5 seconds by default, 1–15 |
| `quiet_seconds` | Continuous readiness for 60 seconds by default, 0–86400 |
| `max_load_percent` | 65 by default, 1–100. One-minute load divided by logical CPU count. Load can exceed 100 |
| `input_idle_seconds` | 0 disables the check. Set 1–86400 on macOS to wait for keyboard and pointer inactivity |
| `min_free_mb` | Minimum available RAM before accepting work, default 0 |
| `min_disk_mb` | Minimum free disk space before accepting work, default 1024 |
| `disk_path` | Directory on the worker storage volume. Defaults to `state` |
| `timeout_minutes` | 35 by default, 1–180. Must cover the controller's timeout |

Docker requires `executor.type` set to `docker` and `executor.config.runner` containing `memory_mb` (256–1048576) and `cpu_millis` (100–256000). Optional `builder` has separate limits and explicitly allows privileged jobs. Combined ceilings must fit the daemon. The Unix `socket` defaults to `/var/run/docker.sock`. Optional `nvidia: true` requires exposed NVIDIA devices, a matching Linux host and the Docker NVIDIA runtime. An NVIDIA job gets access to all exposed devices. A minimum count does not partition GPUs.

Native execution requires `{"type":"native","dedicated_account":true}`. Root is refused. Jobs run as the agent account without CPU or memory cgroups imposed by CrowdCI.

## How offers become jobs

1. The agent reports hardware, current availability, a random installation ID and an executor identity. Docker IDs are hashed. Inventory omits account names, machine names, paths, serials and process lists.
2. The controller reads queued and in-progress runs. Only same-repository push, pull request, dispatch, schedule and release events can generate work. It suppresses a pool if an observed queued job could claim its runner without the required label or trust checks.
3. The controller builds a matching between waiting jobs and ready engines, oldest job first. It prefers higher priority, then the least recently served agent. It can move a tentative match to another compatible worker to fit an additional job. For example, a plain build can move to a CPU-only machine so a GPU job can run at the same time. Only the polling agent's assignment is committed. A live reservation never moves. Each identity and Docker daemon has at most one live reservation.
4. Offers expire after 30 seconds. Queue observations expire after two scan intervals. A failed scan clears its candidates. The controller checks repository visibility and job status again immediately before requesting a one-job registration.
5. The agent checks local capacity, pause state, identity and deadline again before starting. A job already running drains if the machine becomes busy.

`status` shows the most recent offers and per-pool match results. Check `availability` separately from `fit`. For example, an otherwise compatible device can be warming up or paused. A busy agent does not poll while its worker runs. An overdue lease needs investigation and remains reserved.

Linux reports the kernel's available-memory estimate and visible device nodes. macOS estimates available memory from free and inactive pages, and reports the default Metal device and its recommended working set. Host metrics are samples. They cannot guarantee future availability, GPU driver health, or free space inside a desktop Docker VM. Monitor the VM separately and place `disk_path` on the correct filesystem.
