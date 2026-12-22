# HomeOrch: Homelab Container, LLM & GPU Job Orchestrator

**HomeOrch** plans, deploys and manages the containers and services across every machine on your home network — Ubuntu / Debian / Pop!_OS servers, GPU workstations and Windows WSL2 — including **local LLMs** (Ollama, vLLM, Open WebUI) and **AI/ML training jobs**.

It is agentless: nodes are reached over **SSH**, and the machine running HomeOrch is managed through its **local Docker socket**. Nothing needs to be installed on your hosts besides Docker and an SSH server.

---

## 🚀 Features

- **🖥️ Real fleet inventory** — add nodes, test connectivity, and **auto-discover hardware** (CPU cores, RAM, disk, NVIDIA / Intel / AMD GPUs, VRAM via `nvidia-smi`, `lspci`, `/dev/dri`).
- **📦 Live container management** — every container on every node (not only ones HomeOrch deployed): start / stop / restart / remove, CPU & memory stats, tail or **follow logs live**.
- **📈 Host & GPU metrics** — load, memory, disk, and per-GPU utilisation / VRAM / temperature / power.
- **🧠 Placement planner** — scores nodes on GPU vendor & VRAM fit, RAM headroom, port collisions, dependency co-location, shared media volumes and always-on suitability; validates the whole plan (port conflicts, overcommit, missing dependencies, GPU requirements).
- **🔗 Automatic service linking** — templates reference each other (`{{service:ollama:url}}`, `{{service:postgresql:host}}`); services on the same node talk over the compose network, cross-node links use node IP + host port.
- **🔐 Generated secrets** — `{{secret:postgres_password}}` creates a random value once, writes it to the node's `.env` (mode 600) and keeps it out of the compose YAML.
- **🤖 AI Lab**
  - **Local LLMs**: list models on deployed Ollama / llama.cpp / OpenAI-compatible servers, **pull models with live progress** (Ollama library or Hugging Face GGUF repos), delete models, see which are loaded, and **load / unload** llama.cpp models. Servers HomeOrch did not deploy (e.g. a native `llama-server.exe` on Windows) can be registered by URL from the AI Lab.
  - **Training & batch jobs**: launch one-off GPU containers (`--gpus all`, specific devices, shm size, host IPC), track status/exit codes, follow logs, cancel. Relative volumes live under the node's deploy dir so datasets and checkpoints persist.
- **🧪 ML Studio** — plan, train, validate, test, predict with and export neural networks on your own nodes:
  - **Datasets** on any node (YOLO `data.yaml`, class folders, or CSV), inspected over SSH for classes, images per split and label files, and mounted read-only into the run.
  - **Plans**: Ultralytics **YOLO26** / YOLO11 / YOLOv8 (detect, segment, classify, pose, OBB; fine-tune or from scratch) or a **custom PyTorch network** built layer by layer. A live check shows layer shapes, parameters, GFLOPs, estimated GPU memory, mistakes (missing flatten, wrong class count, model/task mismatch) and which node should run it.
  - **Runs** start the Ultralytics container (CUDA image with `--gpus` on NVIDIA nodes, CPU image elsewhere), with live epoch progress and metric charts, per-class mAP / accuracy, plots, predicted images and weights to download.
  - **SAHI sliced inference** for small objects in large images, for prediction and for sliced mAP on a val / test split.
- **🏠 Home Assistant** — manage a Home Assistant OS VM running under libvirt on one of your nodes: power (start / shut down / reboot / force off over SSH with `virsh`; the SSH user must be in the `libvirt` group), HA version, pending Core / OS / Supervisor / add-on updates with one-click install, and full backups (needs a long-lived access token, stored server-side and never returned by the API).
- **🎬 Media** — manage the Jellyfin + Jellyseerr you deployed: libraries with one-click scans, what is playing (direct play or transcode, and on which GPU), Jellyseerr's request queue with approve / decline, and Jellyfin users (create, enable / disable, add to Jellyseerr). **Wire up** finishes Jellyseerr's setup in one click: it connects Jellyfin and its libraries, plus Radarr and Sonarr with the API keys read from their config on the node. Another button turns on hardware transcoding for the node's GPU. Needs a Jellyfin API key; URLs come from the planner.
- **🔄 OS updates** — the Updates tab checks every Linux node (apt, dnf or pacman) for pending package updates, flags security updates, installs them with a live log, reboots when a kernel update needs it and waits for the node to come back, and keeps a history of every run. Per node you can hold back packages and pick a policy: manual, nightly check, or nightly check plus install in a weekly maintenance window with optional auto-reboot. Failures and security updates left for a week raise a Home Assistant notification.
- **🎮 GPU & Gaming mode** — the **GPU** tab shows every NVIDIA card's memory, load, temperature and power, and which jobs, services and models are using it. **Gaming mode**, at the top of every page, stops all of them, holds that machine's GPU queue and tells you how much memory is free. **End gaming** starts the services again and lets the queue go on with the jobs it stopped.
- **🌙 GPU queue** — GPU jobs from ML Studio and AI Lab wait their turn and run one at a time per NVIDIA machine, training first. Each starts either when the GPU is free or **overnight** (11 PM to 7 AM unless you change it on the GPU tab; ML Studio training does so by default). Training that isn't done when the night ends pauses and continues the next night after its last finished epoch, unless you choose **Let it finish**; other jobs can't be continued, so they are left to finish. If a job needs more memory than is free, HomeOrch unloads LLM models and then stops the services you marked **Stop for queued jobs**, and starts those again when no job needs the card. A Windows PC doesn't go to sleep while jobs wait or run.
- **📊 Insights** — the **Analytics** tab samples every node once a minute (CPU, memory, disk, network, GPU, plus CPU / memory / network / restarts per container) and charts it over 1 hour to 30 days, with uptime per node and a summary of deploys, OS updates, ML runs and jobs. **Alerts** for a node offline, a disk nearly full or a container stuck restarting show in the tab and as Home Assistant notifications (thresholds are editable). The **Logs** tab reads a container's logs on request or follows them live, with text and error-level filters and a download; logs are not stored.
- **📖 Docs** — one place for hardware specs, IP assignments, how everything is wired and how it's set up. Nodes come in with what HomeOrch already knows (address, CPU, RAM, disk, GPU, services and their ports); add location, make and model, serial, warranty, MAC, VLAN and Markdown notes, plus devices HomeOrch doesn't manage (router, switches, access points, consoles, smart home). The **IP plan** groups addresses by subnet, the **network map** draws itself from what each device is plugged into, **Notes** holds Markdown runbooks linked to nodes, and duplicate IPs or warranties about to end are flagged. **Export** downloads everything as one Markdown file with a Mermaid diagram, for a backup or to import into Notion or Docmost.
- **📂 Files** — a two-pane file manager for every machine, Linux and Windows, over SSH (SFTP) instead of SMB shares. Browse any folder, upload (files, folders, drag and drop) and download (folders as .zip), create, rename and delete, preview and edit text files, and copy or move files and folders between machines with progress, cancel and a skip / replace choice for existing files. Linux nodes are browsed as the SSH user, with opt-in root access per node.
- **🗄️ Backups** — encrypted, deduplicated backups with [restic](https://restic.net), run in a short-lived `restic/restic` container on the node that holds the data (nothing to install but Docker). Back up folders, Docker volumes and HomeOrch's own database to a folder on any node (reached over SFTP with a key HomeOrch sets up), a restic REST server, or S3-compatible storage such as Backblaze B2. Each job has a schedule, a retention policy (keep last / daily / weekly / monthly / yearly, with prune), containers to stop while it runs (databases), and excludes. The tab shows each job's last result and next run, flags failed or overdue jobs, lists a repository's snapshots, verifies it (`restic check`, optionally reading data back) and restores a snapshot into a new folder or back in place. Failures raise a Home Assistant notification.
- **📚 Catalog + custom services** — built-ins for media, *arr, local LLMs, ML, databases, privacy and monitoring, plus **your own containers** added from the UI.
- **⚡ Deployment** — generates `docker-compose.yml` + `.env` per node, deploys with a live terminal, `docker compose down` to stop, deployment history, and a zip export for GitOps / offline use.
- **🛡️ Security** — API token (generated if you don't set one), cross-site and DNS-rebinding protection, SSH host-key pinning (trust on first use; a changed key is refused), SSH passwords never returned by the API.

### Built-in catalog

| Category | Services |
| :-- | :-- |
| Local LLMs | **Ollama** (GPU), **llama.cpp server** (router mode; CUDA / ROCm / Intel SYCL / CPU image picked per node), **Open WebUI**, **vLLM** (OpenAI API, NVIDIA required) |
| AI apps / RAG | LightRAG (wired to Ollama + PostgreSQL), SearXNG |
| ML training | **JupyterLab** (PyTorch + CUDA), **MLflow** tracking server |
| Databases | PostgreSQL 16 + pgvector, **Qdrant** vector DB |
| Media | Jellyfin (QuickSync / NVENC / VA-API), Jellyseerr, Radarr, Sonarr, Prowlarr, Bazarr, qBittorrent |
| Privacy / monitoring / management | Vaultwarden, AdGuard Home, Uptime Kuma, Portainer CE + Agent |

---

## 🏃 Getting Started

### Option A — Docker (recommended)

```bash
cp .env.example .env        # set HOMEORCH_API_TOKEN and HOMEORCH_LOCAL_HOSTNAME
docker compose up -d --build
```

Open **http://<this-machine>:8000**. On first start the machine running HomeOrch is registered as **“This host”** (managed via `/var/run/docker.sock`). Click **Discover hardware** on it, then add your other machines on the **Nodes** tab.

> Mounting the Docker socket gives HomeOrch root-equivalent control of that host. Always set `HOMEORCH_API_TOKEN` and never expose port 8000 to the internet (use a VPN such as WireGuard/Tailscale for remote access).

### Option B — Run directly (Python 3.11+, Node 18+)

```bash
python -m venv .venv && .venv/bin/pip install -r backend/requirements.txt
(cd frontend && npm ci && npm run build)
HOMEORCH_API_TOKEN=change-me python start.py
```

### Development

```bash
# Terminal 1: API with auto-reload
cd backend && python run.py
# Terminal 2: Vite dev server on http://localhost:5173 (proxies /api to :8000)
cd frontend && npm run dev
# Tests
cd backend && python -m pytest
```

Set `HOMEORCH_SEED_DEMO=true` on an empty database to explore with the example 4-node fleet (fake IPs).

### Configuration

| Variable | Default | Purpose |
| :-- | :-- | :-- |
| `HOMEORCH_API_TOKEN` | *(generated)* | Token every API call must send as `Authorization: Bearer <token>` (the UI asks for it once). If unset, HomeOrch generates one on first start, saves it in `<data dir>/api_token` and prints it in the log. |
| `HOMEORCH_LOCAL_HOSTNAME` | auto-detected | LAN address of the HomeOrch machine for the “This host” node. |
| `HOMEORCH_LOCAL_DEPLOY_DIR` | `/opt/homelab` | Stack directory for the local node. |
| `HOMEORCH_REGISTER_LOCAL_NODE` | `true` | Register the local machine as a node on first start. |
| `HOMEORCH_DATA_DIR` | `backend/data` | SQLite DB, generated secrets, SSH `known_hosts`. |
| `HOMEORCH_SEED_DEMO` | `false` | Seed the example fleet. |
| `HOMEORCH_CORS_ORIGINS` | *(none)* | Extra origins allowed to call the API from a browser, comma-separated. HomeOrch's own origin and localhost are always allowed; requests from any other site are refused. |
| `HOMEORCH_ALLOWED_HOSTS` | *(none)* | Without an API token, HomeOrch only answers on IP addresses, single-label names (`donnas-pc`) and `.local`/`.lan`/`.home`/`.home.arpa`/`.internal` names, which blocks DNS-rebinding attacks. List any other hostname you use here, or set a token. |
| `HOMEORCH_COMMAND_TIMEOUT` | `30` | Seconds per remote command. |
| `HOMEORCH_METRICS_SAMPLER` | `true` | Sample every node each minute for Analytics and alerts. Raw samples kept 7 days, hourly averages 90 days. |
| `HOMEORCH_UPDATE_SCHEDULER` | `true` | Nightly OS update checks and installs in each node's window. Windows use the container's `TZ`. |
| `HOMEORCH_BACKUP_SCHEDULER` | `true` | Run backup jobs at their scheduled times (the container's `TZ`). |
| `HOMEORCH_GPU_QUEUE` | `true` | Start queued GPU jobs and pause training when the night ends (the container's `TZ`). When off, NVIDIA GPU jobs stay queued. |
| `HOMEORCH_RESTIC_IMAGE` | `restic/restic:0.18.0` | Image that runs restic on the nodes. |

---

## 🔑 Preparing your nodes

Every node needs **Docker Engine + the compose plugin** and an SSH server. The SSH user must be able to run `docker` without sudo:

```bash
sudo apt update && sudo apt install -y openssh-server
sudo systemctl enable --now ssh
sudo usermod -aG docker $USER      # log out/in afterwards
ssh-copy-id homelab@<node-ip>      # from the HomeOrch machine: key auth is recommended
```

### OS updates

Checking for updates needs nothing extra (on Arch, install `pacman-contrib` for `checkupdates`). To install updates and reboot from HomeOrch, open the node's row in the **Updates** tab and click **Prepare**. It installs `/usr/local/sbin/homeorch-update` (root-owned, fixed subcommands only) and `/etc/sudoers.d/homeorch-update`, which lets the SSH user run that one file with `sudo` and nothing else. The sudo password you type is used for that SSH session only and is not stored. Set `TZ` (e.g. `America/Toronto`) so maintenance windows use your local time.

### Backups

Nodes only need Docker. A repository in a **folder on a node** is reached over SFTP as that node's SSH user (also by backups of that node itself, so every file in it has one owner), with a key HomeOrch generates once and adds to the user's `~/.ssh/authorized_keys` (as a `restrict` key: no forwarding or PTY). That user needs write access to the folder, or to its parent so restic can create it. A repository on the machine running HomeOrch is mounted directly and can only be used by jobs on that machine. Each repository gets a generated password: open **Password** in the Backups tab and keep a copy outside HomeOrch, because the backups can't be read without it. Restores into a folder go to `<deploy dir>/backups/restore/` unless you choose another path.

### Files

The **Files** tab works over SFTP, which comes with the SSH server, so Linux nodes need nothing extra. Files are read and written as the node's SSH user. For system folders and other users' files, click the shield in a pane and **Enable root access**: HomeOrch adds `/etc/sudoers.d/homeorch-files`, which lets the SSH user start the SFTP server (`sftp-server`) as root and nothing else, using the sudo password once without storing it. Each pane then has a **User / Root** switch. The same dialog turns it off again. Root access means anyone holding HomeOrch's API token can change any file on that node.

**Windows PCs** need the OpenSSH Server that ships with Windows (Docker isn't needed for file access):

```powershell
# Admin PowerShell
Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
Start-Service sshd; Set-Service sshd -StartupType Automatic
```

Then add the PC in **Nodes** with OS **Windows (OpenSSH, files only)**, your Windows user name and password (or a key). An administrator account sees every drive with full access; `/` lists the drives, and paths can be typed as `C:\Users\me`. Other tabs that need Docker will show the PC as offline.

The machine running HomeOrch is the **This host** node. Under Docker that is the container's own filesystem, so to reach the PC's files add it as a separate Windows node with hostname `host.docker.internal`.

### GPU nodes

- **NVIDIA** (LLMs, training): install the driver and the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html), then `sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker`. Verify with `docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi`.
- **Intel QuickSync / AMD VA-API** (transcoding): `/dev/dri` must exist; HomeOrch maps it into Jellyfin automatically. AMD ROCm compute also maps `/dev/kfd`.
- Run **Discover hardware** after setup so the planner knows the GPU vendor, count and VRAM.

### Windows WSL2

1. Inside WSL: `sudo apt install -y openssh-server && sudo service ssh start`.
2. Use a custom port (e.g. `2222`) in `/etc/ssh/sshd_config` if Windows OpenSSH already uses 22, and forward it from Windows (`netsh interface portproxy`) or use WSL mirrored networking.
3. For GPU workloads, Docker Desktop's WSL2 backend or Docker Engine + NVIDIA Container Toolkit inside WSL both work.

---

## 🧪 Typical workflows

**Run a local LLM stack** — Planner → enable *Ollama* and *Open WebUI* → Auto-Optimize (Ollama lands on your NVIDIA node) → Deploy → AI Lab → pull `qwen2.5:7b`. Open WebUI is automatically pointed at Ollama.

**Fine-tune a model** — AI Lab → Training & Batch Jobs → pick the GPU node, an image such as `pytorch/pytorch:latest`, command `python /workspace/train.py`, volumes `./workspace:/workspace`, `./checkpoints:/checkpoints` → Launch → follow the logs. Track experiments with the *MLflow* service.

**Add your own service** — Catalog → *Add custom service* → image, ports, volumes, env (placeholders allowed) → it shows up in the planner and deploys like the built-ins.

---

## 📁 Repository Structure

```
HomeLabManagement/
├── backend/
│   ├── app/
│   │   ├── config.py            # Env-driven settings
│   │   ├── database.py          # SQLite persistence + schema migrations
│   │   ├── models.py            # Pydantic schemas
│   │   ├── context.py           # Shared request helpers
│   │   ├── services/
│   │   │   ├── executor.py      # Local / SSH command execution (TOFU host keys)
│   │   │   ├── docker_ops.py    # Containers, logs, stats, hardware discovery, metrics
│   │   │   ├── catalog.py       # Built-in service templates
│   │   │   ├── planner.py       # Validation + scoring placement engine
│   │   │   ├── compose_gen.py   # Compose/.env generation, placeholders, GPU passthrough
│   │   │   ├── deployer.py      # compose up / down streaming
│   │   │   ├── jobs.py          # Training / batch job containers
│   │   │   ├── llm.py           # Ollama / OpenAI-compatible model management
│   │   │   └── streaming.py     # Blocking-stream → async bridge with cancellation
│   │   └── routers/             # nodes, fleet, services, planner, deploy, jobs, llm
│   └── tests/                   # API + unit tests (fake executor, no real hosts needed)
├── frontend/src/components/     # Topology, Planner, Nodes, Containers, AI Lab, Catalog, Deploy
├── Dockerfile                   # Multi-stage: builds the UI, bundles docker CLI
├── docker-compose.yml
└── .env.example
```

API docs are served at **/docs** (OpenAPI).
