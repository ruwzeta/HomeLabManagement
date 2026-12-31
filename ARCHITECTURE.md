# HomeOrch Architecture

HomeOrch plans, deploys and operates containers across the machines on a home network, with first-class support for local LLM servers and GPU training jobs.

---

## 1. Overview

```mermaid
graph TD
    UI["Web UI (React + Tailwind)"] -->|REST + streamed text| API["FastAPI backend"]
    API --> DB[("SQLite: nodes, allocations, custom services, jobs, secrets, deploy history")]
    API --> EX{"Executor"}
    EX -->|"local shell + /var/run/docker.sock"| LOCAL["This host"]
    EX -->|"SSH / SFTP (paramiko)"| N1["Linux server"]
    EX -->|"SSH / SFTP"| N2["GPU workstation"]
    EX -->|"SSH / SFTP"| N3["Windows WSL2"]
    API -->|"HTTP"| OLLAMA["Ollama / vLLM APIs on nodes"]
```

Everything that touches a node goes through the **Executor** interface (`run`, `stream`, `write_file`):

- `LocalExecutor` — runs commands on the HomeOrch machine.
- `SSHExecutor` — runs commands over SSH. Host keys are pinned on first use in `data/known_hosts`, and a changed key is refused.

Container management, metrics, discovery, deployment and jobs all use the `docker` CLI through the executor. No agent runs on the nodes.

Blocking work runs in worker threads. Long streams (`docker logs -f`, `docker compose up`) are bridged to async responses by `iterate_blocking`. It signals a stop event when the client disconnects, so threads and SSH channels are released.

## 2. Data model

| Entity | Notes |
| :-- | :-- |
| **Node** | Connection (`ssh`/`local`), hardware (CPU, RAM, disk, `gpu_vendor`, `gpu_count`, `gpu_vram_gb`), deploy dir, live status. |
| **ServiceTemplate** | Built-in (`catalog.py`) or custom (DB). Image, ports, volumes, env, command, GPU preference/requirement, VRAM, `always_on`, `api_kind`. |
| **ServiceAllocation** | Service → node, enabled flag, port/env/volume overrides. |
| **Job** | One-off container (`homeorch-job-<id>`, labelled `homeorch.job`) with GPU/shm/IPC options and tracked status. |
| **Secret** | Random value generated on first use of `{{secret:name}}`. |
| **DeploymentLog** | Output and result of every deploy / stop. |
| **NodeUpdateState** | Per node: update policy (mode, window, auto-reboot, held packages), package manager, helper status, last check result (pending packages, security count, reboot needed). |
| **UpdateRun** | History of every OS update check, install, reboot and helper install, with its log. |
| **MLDataset** | A dataset folder (or CSV file) on a node, its format, and the last inspection (classes, images per split). |
| **MLPlan** | Framework (Ultralytics or custom PyTorch), task, base model or layer list, input shape, dataset, training parameters. |
| **MLRun** | One train / val / test / predict / export of a plan: its job, node, device, progress, metrics, per-class results. |
| **NodeDocInfo / DocDevice** | Docs details for a node (keyed by node id), or a device HomeOrch doesn't manage: type, IP and how it's assigned, MAC, VLAN, uplink (`connected_to` another node or device, link type, port), location, make / model / serial, purchase and warranty dates, specs, Markdown notes. |
| **DocPage** | A Markdown notes page with tags and the nodes / devices it is about. |
| **BackupTarget** | A restic repository: a folder on a node, a REST server URL, or an S3 URL with keys; its password (generated, write-only), and what the last snapshot listing found. |
| **BackupJob** | What to back up (folders, Docker volumes, HomeOrch's database) on which node into which target, excludes, containers to stop, schedule, retention, and the last result. |
| **BackupRun** | Every backup, restore and check: node, trigger, status (`warning` when some files couldn't be read), snapshot id, stats, log. |

Schema changes are applied at startup by adding missing columns, so existing databases upgrade in place.

## 3. Planning

- **Validation**:
  - port collisions per node
  - RAM overcommit (error) and high usage (warning)
  - CPU overcommit
  - GPU requirement vs. vendor
  - VRAM fit
  - always-on services placed on WSL desktops
  - missing dependencies
  - enabled-but-unassigned services
- **Auto-placement**: a greedy pass that places GPU-hungry services first. Each candidate node is scored on:
  - GPU vendor match and VRAM fit
  - RAM headroom (10% kept back for the OS)
  - port collisions
  - co-location with dependencies and dependents
  - shared absolute host paths (e.g. `/media/*`, so the *arr stack lands with Jellyfin)
  - always-on suitability
  - keeping GPU boxes free for workloads that need them

## 4. Compose generation

Per node, HomeOrch renders one compose project, with every service on a shared `homelab-network`. Templates can contain placeholders:

| Placeholder | Resolves to |
| :-- | :-- |
| `{{service:<id>:url|host|port[:cport]}}` | Same node → `http://<container>:<container-port>`; other node → `http://<node-ip>:<host-port>` |
| `{{node:host}}` | This node's address |
| `{{self:port:<cport>}}` | This service's published port |
| `{{secret:<name>}}` | `${SECRET_<NAME>}` in YAML; value written to `.env` (mode 600) |

GPU passthrough is derived from the node's vendor:

| Node GPU vendor | Compose output |
| :-- | :-- |
| NVIDIA | `deploy.resources.reservations.devices` (count or `all`) |
| Intel | `/dev/dri` |
| AMD | `/dev/dri` + `/dev/kfd` |

A template's `gpu_images` swaps the image when the GPU is passed through, e.g. llama.cpp uses `server-cuda`, `server-rocm` or `server-intel`, and falls back to the CPU `server` image.

## 5. API surface

| Prefix | Purpose |
| :-- | :-- |
| `/api/nodes` | CRUD, `test-ssh`, `discover`, `metrics`, `containers` (+ actions, logs, follow), `stats`, `images` |
| `/api/fleet/metrics` | Metrics for every node, gathered in parallel |
| `/api/services` | Catalog, custom services, allocations |
| `/api/planner` | `validate`, `auto-optimize`, `apply-recommendations` |
| `/api/deploy` | `preview`, `execute/{node}/stream`, `stop/{node}/stream`, `history`, `export-all` |
| `/api/jobs` | Launch, list (status refreshed), logs / follow, cancel, delete |
| `/api/updates` | Overview, `check-all`, per node `check`, `policy`, `prepare`, `apply`, `reboot`; `runs/{id}/stream` tails a background run; `history` |
| `/api/ml` | `datasets` (+ `inspect`), `plans` (+ `check`, also for unsaved drafts), `runs` (+ `logs`, `cancel`, `resume`, `artifacts`, `files/{path}`) |
| `/api/llm` | Endpoints (deployed + registered `external`), models, loaded models, pull (streamed), load / unload (llama.cpp), delete |
| `/api/insights` | `summary`, per node `metrics` and `containers` history (`?range=` 1h, 24h, 7d or 30d), `alerts`, `alert-settings` |
| `/api/backups` | Overview (jobs with next run / overdue, targets, running runs); `targets` (+ `password`, `snapshots`, `check`, `restore`); `jobs` (+ `run`); `runs` (+ `stream`, `cancel`); `homeorch.db` download |
| `/api/files` | Per node: info (home, drives, root access), `list`, `preview`, `download` (folders as zip), `upload` (PUT, body streamed), `mkdir`, `rename`, `delete`, `root-access`; `transfers` (start, list, cancel, clear) |
| `/api/docs` | Overview (nodes merged with devices, plus issues), `nodes/{id}` details, `devices`, `pages`, `export.md` |
| `/api/media` | `config`, `status`, Jellyfin `scan` / `transcoding`, `users` (+ create, enable / disable, `import` into Jellyseerr), Jellyseerr `requests` (+ approve / decline), `wire` |
| `/api/packs` | Service packs with their state (available, partial, installed, split) and current form values; `{id}/install` (node, form values, optional members to skip) and `{id}/remove` |
| `/api/connectors` | Service Hub: every followed service with health, uptime, credential state and backup coverage; `check` (run checks now); `unmanaged` and `adopt` (containers HomeOrch didn't start); per service `widgets`, `actions/{id}` (`restart` is always there), `credential` (pasted keys, write-only), `release` (stop following an adopted container) |
| `/api/agents` | Hermes Agent and Pi coding agent: placement and URLs, per agent `status`, `model` (writes Hermes' `config.yaml` or Pi's `models.json` + `settings.json` in the container to use one of HomeOrch's LLM endpoints), `cloud-model` (Anthropic, OpenAI, Gemini or OpenRouter: the key is stored as a per-agent `{{secret:<agent>_<provider>_api_key}}` and set as the provider's env var on the agent's allocation, so it reaches the container on the next deploy), `chat` (NDJSON stream; Hermes through its OpenAI-compatible gateway with `X-Hermes-Session-Id`, Pi as `pi --mode json --session-id` run with `docker exec`), Hermes `dashboard-login` |

All `/api/*` routes except `/api/health` require `Authorization: Bearer <token>`. The token is `HOMEORCH_API_TOKEN`, or one generated on first start and kept in `<data dir>/api_token` (mode 0600). A `?token=` query parameter is also accepted on GET requests, for download links.

Independently of the token, `app/security.py` refuses browser requests from other sites (an `Origin` that isn't HomeOrch's own, localhost, or listed in `HOMEORCH_CORS_ORIGINS`) and, when no token is set, requests whose `Host` is a public DNS name not listed in `HOMEORCH_ALLOWED_HOSTS` (DNS rebinding). The host agent refuses anything that looks like a browser request (`Origin` / `Sec-Fetch-Site` headers, or a public `Host`). ML artifacts are served with `nosniff` and a sandboxing CSP, only raster images, JSON and plain text are shown inline, and symlinks in a run folder can't point outside it.

## 6. OS updates

- **Checks** run as the SSH user: `apt list --upgradable`, `dnf check-update` (+ `updateinfo --security`), or `checkupdates` (+ `arch-audit`). Reboot needed comes from `/var/run/reboot-required`, `dnf needs-restarting -r`, or a missing `/usr/lib/modules/$(uname -r)`.
- **Root access** goes through one helper, `backend/app/services/homeorch-update.sh`, installed as `/usr/local/sbin/homeorch-update` with a sudoers rule for that path only. It accepts `version`, `refresh`, `apply [held...]` and `reboot`, and validates package names.
- **Installs and reboots** run in a worker thread on the server; the UI only tails the log, so closing the browser never interrupts an upgrade. A run refuses to start if another package manager is running or `/` has under 1 GB free, compares running containers before and after, and after a reboot waits up to 10 minutes for a new boot id over SSH. Reboots are skipped while a HomeOrch job runs on the node.
- **Scheduler** (`update_scheduler.py`): every 5 minutes, one node at a time. Nodes on `check` or `install` get a check every 23 hours; `install` nodes get updates in their 3-hour window, and a window missed while HomeOrch was off is caught up within 24 hours without a reboot.
- **Notifications** go to Home Assistant as persistent notifications when an install or reboot fails, containers are missing afterwards, or security updates have waited 7 days.

## 7. ML Studio

- **Plan check** (`ml_planner.py`) works without torch: it propagates shapes through a custom network, counts parameters, reads YOLO sizes from the Ultralytics model tables, estimates training and inference memory, and ranks nodes (NVIDIA VRAM fit, CPU cores, online, and that the dataset lives there).
- **Runs** are jobs. HomeOrch writes `runner.py` (`homeorch_ml_runner.py`) and `config.json` into `<deploy_dir>/ml/runs/<id>/` and starts `ultralytics/ultralytics:latest` (NVIDIA, with `--gpus`) or `:latest-cpu`. Mounts: `<deploy_dir>/ml` at `/ml` (base weights cache in `/ml/models`), the dataset read-only at `/data`, a prediction source at `/source`. The runner rewrites `data.yaml` paths to the mount.
- **Reporting**: the runner rewrites `progress.json` every epoch and writes `result.json` once (status, metrics, per-class rows, summary). HomeOrch reads both over SSH when runs are listed; a container that exits without a result is marked failed with its exit code.
- **Resuming**: training keeps `resume.pt` (weights, optimizer and schedule of the last finished epoch), replaced in one step so a power cut can't leave half a file, and deleted once training finishes. `POST /api/ml/runs/{id}/resume` continues a cancelled or failed training run in the same folder with its saved `config.json` and job, so later edits to the plan don't affect it. Runs without `resume.pt` fall back to Ultralytics' `last.pt`.
- **SAHI** is pip-installed into the container on first use. Predict runs `get_sliced_prediction` per image and saves visuals; val / test with SAHI matches sliced predictions to the YOLO labels and computes mAP with Ultralytics' `ap_per_class`.
- **Custom networks** are `nn.Sequential` models trained on class folders or CSV (inputs and regression targets are standardised; the scaling is stored in the checkpoint) and export to ONNX or TorchScript.
- AMD and Intel GPUs run on the CPU image for now.

## 8. Media (Jellyfin + Jellyseerr)

- **URLs** come from the planner: where `jellyfin` and `jellyseerr` are allocated, as `http://<node>:<host-port>`, unless overridden in the Media tab. Requests go over the services' REST APIs (`media.py`): Jellyfin with `Authorization: MediaBrowser Token=…`, Jellyseerr with `X-Api-Key`. Keys are stored in `app_settings` and never returned.
- **Wire up** (`POST /api/media/wire`): with no Jellyseerr key yet, HomeOrch signs in to Jellyseerr with a Jellyfin admin login, running Jellyseerr's first-time setup if its media server is not configured, then reads the Jellyseerr API key from `/api/v1/settings/main`. The password is not stored. Then it points Jellyseerr at Jellyfin as Jellyseerr reaches it (`jellyfin:8096` on the same node, node IP otherwise), syncs and enables every library, and adds Radarr and Sonarr where they are placed. Their API keys are read over SSH from `<config volume>/config.xml`. A fresh Radarr/Sonarr gets a root folder (`/movies`, `/tv`), and an existing Jellyseerr entry only has its connection refreshed. It finishes setup and starts a full Jellyfin scan in Jellyseerr.
- **Transcoding** sets Jellyfin's encoding options from the node's GPU vendor (NVENC, QSV or VA-API on `/dev/dri/renderD128`, H.264/HEVC decode). The device passthrough itself comes from compose generation.

## 9. Insights (Analytics, alerts, Logs)

- **Sampler** (`insights.py`): every minute, all nodes in parallel, one executor session each. It runs the host metrics script (which also reads `/proc/stat` and `/proc/net/dev`, skipping loopback, Docker and VM bridges), then `docker stats --no-stream` and `docker inspect` restart counts. CPU % and network rates are the difference between two samples, so a counter reset (reboot, recreated container) leaves a gap.
- **Storage**: `node_samples` and `container_samples` (one row per minute, kept 7 days) and `*_hourly` averages (kept 90 days), rolled up at each new hour. 1h and 24h charts read raw samples in 1- and 5-minute buckets, 7d and 30d read hourly averages in 1- and 3-hour buckets. Nothing is collected while HomeOrch is stopped; the charts show that as a gap.
- **Alerts** (`alert_events`): node unreachable for `offline_minutes`, disk at `disk_percent`, or a container restarting `restart_count` times in `restart_window_minutes`. An event opens once per condition, posts a Home Assistant persistent notification, and closes (dismissing the notification) when the condition clears. Settings live in `app_settings` under `alerts`.
- **Logs** are not collected: the Logs tab calls the existing `docker logs` and `docker logs -f` endpoints when asked.

## 10. Docs

- **Entries** (`services/docs.py`) merge every node with its `doc_node_info` row and every `doc_devices` row. A node's IP is the one typed in the docs, else its SSH hostname when that is an address. Its services are the enabled allocations, with host ports after overrides and a link on the first TCP port (not for databases).
- **Issues** are computed on read: the same IP on two entries, an uplink to something deleted, uplinks that loop, a warranty ended or ending within 30 days. Deleting a node or device clears uplinks and page links that pointed at it, and the API refuses an uplink to itself or to an unknown id.
- **Network map**: the UI lays out the uplink tree top-down (leaves get a slot, parents centre over their children); entries with no uplink and nothing below them are listed separately.
- **Export** (`GET /api/docs/export.md`): issues, the IP table, the map as a Mermaid flowchart, a section per entry, then every page with its headings demoted under the page title. Notes are rendered in the UI by a small Markdown renderer that builds React elements (no raw HTML, only http(s) links).

## 11. Backups

- **Runner** (`restic.py`): every step is a `docker run --rm restic/restic` on a node, labelled `homeorch.backup=<run id>`. Folders are mounted read-only under `/hostfs` (so `/etc` can't shadow the container's own), volumes under `/volumes/<name>`, and a consistent copy of HomeOrch's database (SQLite online backup, uploaded over SFTP and deleted afterwards) at `/homeorch`. Snapshots keep those paths, which is how an in-place restore mounts each one back read-write at its origin. Repository location, password and S3 keys go in `<deploy dir>/backups/.homeorch/<target>.env` (mode 600, directory 700) passed with `--env-file`, never on a command line. The restic cache lives in `<deploy dir>/backups/.cache`.
- **Repositories in a folder on a node** are opened over SFTP (`sftp.command`) as that node's SSH user, even by the node itself, so a root container never leaves files the SFTP user can't change. HomeOrch's ed25519 key (generated once, kept in `app_settings`) is copied to the node running restic and added to the repository node's `authorized_keys` with `restrict`; host keys are trusted on first use from the node running restic. Only a repository on the HomeOrch machine (a `local` node) is bind-mounted, and only its own jobs can use it.
- **A backup** checks that each folder and volume exists (`docker run -v` would quietly create an empty volume), opens the repository (`cat config`; exit 10 creates it with `init`, anything else such as a wrong password fails), clears stale locks, stops the listed containers that are running, runs `backup --json --host <node id> --tag homeorch --tag job:<id>`, starts the containers again, then `forget --group-by host,tags` with the job's `--keep-*` rules (plus `--prune`). Exit 3 (unreadable files) is a warning, not a failure.
- **Runs** work like OS updates: a worker thread, a log the UI tails, one run per node and per repository at a time. Runs found `running` after a restart are marked failed. Cancel removes the run's container by label.
- **Scheduler** (`backup_scheduler.py`): every minute, starts each job whose scheduled time has passed (once per slot, caught up within 24 hours), one at a time. New and rescheduled jobs only count times from then on. A job is overdue when its last success is older than the longest gap in its schedule plus 6 hours. Failures post a Home Assistant notification, cleared by the next success.

## 12. Files

- **Access** (`services/files.py`): SFTP over the node's SSH connection (paramiko), or `os` for the `local` node. Paths in the API are SFTP-style POSIX strings; Windows' OpenSSH SFTP server spells them `/C:/Users/me`, and HomeOrch shows `/` there as the list of drives (from the server's root listing, or by trying each letter). `C:\x` typed by the user is normalised to `/C:/x`.
- **Sessions** are pooled per node and user/root for 90 seconds, so browsing reuses one SSH connection. A changed node (host, port, user, credentials) gets a new key, so stale sessions aren't reused.
- **Root** on Linux: `/etc/sudoers.d/homeorch-files` allows `<user> ALL=(root) NOPASSWD: <sftp-server>` (path from a fixed list). A root session runs `sudo -n <sftp-server>` on an exec channel and speaks SFTP over it. Installing it works like the OS update helper (password file in a `mktemp -d` folder, `visudo -c`, `install`); removing it deletes the file through the root session.
- **Uploads** stream the request body to `.<name>.homeorch-part` next to the target and rename it into place when complete, keeping an existing file's mode (and owner, as root). Downloads are always `attachment` with `nosniff`; folders are zipped on the fly (deflate level 1, zip64, links skipped, unreadable files listed in `_HOMEORCH_ERRORS.txt`). Previews return at most 512 KB as JSON text.
- **Transfers** run in a worker thread with their own connections (the source and destination may be the same node, or root and user on one node). A scan lists every item first for totals, then folders are created and files copied in 1 MB chunks through HomeOrch to a `.homeorch-part` file, which is renamed into place (mode and mtime kept where both sides are POSIX). Links are recreated between POSIX nodes and skipped otherwise. A move within one node is a rename when possible; otherwise the copy runs and sources are deleted only if every part of them copied. Transfers live in memory (last 30) and stop if HomeOrch restarts.

## 13. GPU, Gaming mode and the queue

- **Readings**: remote nodes run `nvidia-smi` over SSH in the metrics script. HomeOrch's own container gets no GPU, so for the `local` node `docker_ops.fill_host_gpus` asks the host agent (`GET /gpu`), which runs the host's `nvidia-smi`. A failed request isn't repeated for a minute. The first good answer also records the GPU on the node.
- **What uses the GPU**: running containers with an NVIDIA device request (or the `nvidia` runtime and `NVIDIA_VISIBLE_DEVICES`), split into jobs (`homeorch.job` label) and services, plus models loaded in LLM servers on that node. Processes outside Docker aren't listed: under Windows, `nvidia-smi` can't attribute memory to them.
- **Gaming mode** (`services/gaming.py`, one `gaming:<node id>` document in `app_settings`): `start` saves the state first, so the queue starts nothing more on the node, then stops GPU containers with 10 seconds' grace and unloads models from servers it didn't stop. The list of containers is saved before the first stop, so `end` can start them again after a restart of HomeOrch. A start that a restart cut short is marked `attention` at the next startup, which offers a retry. Jobs it stops go back to the front of the queue. A job whose `docker run` was still pulling its image is stopped as soon as it launches.
- **Clean stops**: jobs run with `docker run --init`, because a program running as PID 1 ignores SIGTERM unless it handles it. The ML runner turns SIGTERM into a cancelled result.
- **Queue** (`services/gpu_queue.py` decides, `services/gpu_jobs.py` starts, stops and requeues one job): every job with `gpus` on an NVIDIA node is saved as `queued`; other jobs launch at once as before. A job's `queue` field stays while it runs, so it can be put back. A tick every 30 seconds, or right after a change, looks at each node under a lock: it pauses overnight training outside the window, and if no HomeOrch job runs there it starts the next one (stopped jobs first, then training, then by time queued).
- **Making room**: the need is the planner's estimate for ML Studio runs, capped at 85% of the card, and is compared with the live reading. AI Lab jobs and batch size -1 have no known need, so room is always made for them. Services stopped for a job are saved per node before the first stop. A job that still doesn't fit waits, shows why, and makes room again after 10 minutes at the earliest.
- **Pausing** is a `docker stop` plus a requeue. ML Studio runs always launch from the `config.json` in their folder and continue if a saved epoch exists, so a first start, a new night and a manual resume are the same step.
- **Interrupted starts**: a job that was `pending` when HomeOrch stopped, or whose connection was lost during `docker run`, stays `pending` until the node answers. It then takes over the state of its container, running or finished, and is queued again if there is none. The old container is removed before a job becomes `pending`, so one that is found belongs to that start.
- `POST /awake` on the host agent restarts Windows' countdown to sleep; HomeOrch calls it on every tick while jobs wait or run.
- API: `GET /api/gpu/queue`, `PUT /api/gpu/queue/settings`, `POST /api/gpu/queue/{job_id}/when`.

## 14. Service connectors (Service Hub)

- **Connectors** (`ServiceTemplate.connector`, defaults in `services/connector_catalog.py`): a health check (`http` path on a container port, below 500 or listed statuses counts; `tcp`; or `container` state only), a credential (`config_file` read from the service's own file through its volumes and cached 10 minutes, `paste` kept in `app_settings`, `media` / `home_assistant` reusing those tabs' keys; sent as a header, Basic auth or a query parameter), up to six widgets (a dotted JSON path, `#` to count a list, `where` to count matching items), actions (API calls, plus a built-in container restart), a backup hint (container paths mapped to node folders; none means every read-write bind mount, an empty list means nothing worth keeping) and the web UI port and path. A template without one gets an HTTP check of its first TCP port, or a container check. Home Assistant joins as an outside service once its URL and token are saved.
- **Checks** (`services/connectors.py`): every minute, one `docker ps -a` per node, then HTTP / TCP checks of running containers (16 at a time, 5 s timeout). States: up, down (container runs, check fails), stopped, missing (no container), unknown (node unreachable). Results live in memory; up/down/stopped are sampled into `service_health` (7 days) for the 24 h uptime. Insights alerts (`service:<id>`) open after `service_down_minutes`.
- **Backups**: a service counts as backed up when one backup job on its node holds every folder (or a parent) and volume from its hint. The card creates a nightly job with those sources.
- **Adopting** (`services/adopt.py`): running containers outside HomeOrch's compose project (not jobs, not HomeOrch's own) are listed with the catalog service they look like (`planner.match_service`). Adopting stores an allocation with `managed=False` and the container's name; ports and folders come from `docker inspect` as overrides, or become a new custom template (environment minus the image's own). Unmanaged allocations are left out of compose generation, reached by node address and published port even from the same node, and kept in place by auto placement.
- **Compose import** (`services/compose_import.py`): drafts custom templates from a pasted or linked compose file (https, public addresses only, 500 KB). Named volumes become folders under the deploy dir; `${VAR:-default}` takes the default; build, env_file, port ranges and unset variables come back as warnings.
- **Service packs** (`services/packs.py`, `/api/packs`, Packs tab): apps made of several containers (Immich so far). A pack lists catalog services (its members, some optional), the install form's questions (each sets one member's volume folder or env variable) and next steps. Install writes one allocation per member, all on one node, then the usual Deploy starts them; members reach each other by container name, so the planner warns when a pack is split across nodes. Remove turns members off unless another enabled service depends on them; data folders stay. Generated secrets are 32 letters and digits.

## 15. Technology

- **Backend**: Python 3.12, FastAPI, Pydantic v2, aiosqlite, paramiko, httpx.
- **Frontend**: Vite, React 19, Tailwind CSS, lucide-react.
- **Packaging**: a multi-stage Docker image that builds the UI and bundles the Docker CLI and compose plugin.
