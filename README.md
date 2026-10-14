# HomeOrch: Multi-Node Homelab Planner & Orchestrator

**HomeOrch** is a modern, high-performance web application designed to **plan, optimize, deploy, and manage multi-node homelab setups** across heterogeneous operating systems (**Ubuntu**, **Pop!_OS**, and **Windows WSL2**).

---

## 🚀 Key Features

- **🌐 Fleet Topology Visualizer**: Real-time interactive dashboard tracking hardware specifications, RAM/CPU allocation budgets, GPU models, and cross-node network links across all 4 devices.
- **🧠 Intelligent Placement Engine**:
  - **GPU Affinity**: Matches GPU transcoding workloads (Jellyfin with Intel QuickSync / NVENC) and AI workloads (LightRAG with NVIDIA CUDA) to hardware-equipped nodes.
  - **Port Collision Prevention**: Verifies that no two containers bind to the same host port on the same physical/virtual node.
  - **Resource Quotas**: Balances memory and CPU allocations so no node is oversubscribed.
  - **Cross-Node Service Linking**: Automatically configures environment variables so distributed services (e.g., Jellyseerr on Node 1 connecting to Jellyfin on Node 3 and Sonarr on Node 2) know each other's target IP and exposed ports.
- **📦 Pre-Seeded Production Catalog**:
  - **Media Stack**: Jellyfin, Jellyseerr, Radarr, Sonarr, Prowlarr, Bazarr, qBittorrent
  - **AI & Search**: LightRAG (Graph RAG with Ollama/PostgreSQL connection), SearXNG (private metasearch)
  - **Databases & Privacy**: PostgreSQL 16 (with `pgvector`), Vaultwarden, AdGuard Home
  - **Management**: Portainer CE Server on Node 1, Portainer Agents on Nodes 2, 3, and 4
- **⚡ SSH & Docker Orchestration**:
  - Test remote SSH connectivity, inspect Docker daemon versions, and check running containers.
  - One-click deployment: transfers generated `docker-compose.yml` and `.env` via SFTP and runs `docker compose pull && docker compose up -d` with a **live streaming terminal**.
  - **Export All (.zip)**: Download tailored compose stacks for offline or GitOps management.

---

## 🖥️ Pre-Seeded 4-Node Fleet Architecture

HomeOrch comes pre-configured with the 4 devices requested:

| Node | Operating System | Role & Hardware | Assigned Services |
| :--- | :--- | :--- | :--- |
| **Ubuntu Server 01** | Ubuntu Linux | **Media Core & Primary Storage**<br>8 Cores, 32 GB RAM, Intel QuickSync GPU | Jellyfin, Jellyseerr, Radarr, Sonarr, Prowlarr, Bazarr, qBittorrent, **Portainer CE Server** |
| **Ubuntu Server 02** | Ubuntu Linux | **Database & Core Stack**<br>4 Cores, 16 GB RAM, High-I/O Storage | **PostgreSQL (pgvector)**, Vaultwarden, Portainer Agent |
| **Pop!_OS Workstation** | Pop!_OS Linux | **AI & GPU Compute**<br>12 Cores, 64 GB RAM, NVIDIA RTX 4070 (CUDA) | **LightRAG** (Graph RAG indexing), Portainer Agent |
| **Windows WSL2** | Windows WSL2 | **Secondary Dev & Search**<br>8 Cores, 16 GB RAM | **SearXNG** (Metasearch engine), Portainer Agent |

---

## 🏃 Getting Started

### Prerequisites
- Python 3.11+
- Node.js 18+ (for building frontend)
- Docker & Docker Compose (on your homelab nodes)

### 1. Launching HomeOrch

You can launch the complete application with a single command:

```powershell
# Using the pre-configured virtual environment
python start.py
```

The web dashboard is now live at:
👉 **[http://localhost:8000](http://localhost:8000)**

### 2. Running in Development Mode

If you wish to make changes to the frontend with instant hot-reloading:

```bash
# Terminal 1: Backend
cd backend
python run.py

# Terminal 2: Vite React Frontend
cd frontend
npm run dev
```
Vite will run on `http://localhost:5173` with automatic API proxying to port 8000.

### 3. Running via Docker

HomeOrch can also run inside Docker:

```bash
docker compose up -d --build
```

---

## 🔑 Setting Up Remote SSH Access for Nodes

HomeOrch connects agentlessly over SSH to manage Docker containers:

### Ubuntu & Pop!_OS:
Ensure OpenSSH server is running:
```bash
sudo apt update && sudo apt install -y openssh-server
sudo systemctl enable --now ssh
```

### Windows WSL2:
To enable SSH into your WSL2 environment from the local network:
1. Inside WSL, install and enable OpenSSH:
   ```bash
   sudo apt install -y openssh-server
   sudo service ssh start
   ```
2. Set a custom port (e.g. `2222`) in `/etc/ssh/sshd_config` if port 22 is used by Windows OpenSSH.
3. In HomeOrch, enter your WSL port (`2222`) and credentials.

---

## 📁 Repository Structure

```
HomeLabManagement/
├── backend/
│   ├── app/
│   │   ├── config.py           # Application settings and paths
│   │   ├── database.py         # Async SQLite persistence (nodes, allocations)
│   │   ├── models.py           # Pydantic schemas
│   │   ├── services/
│   │   │   ├── catalog.py      # Service definitions (Jellyfin, *arr, LightRAG, etc.)
│   │   │   ├── planner.py      # Placement optimizer & constraint solver
│   │   │   ├── compose_gen.py  # Docker compose and .env generator
│   │   │   └── ssh_runner.py   # SSH client, SFTP file push, live log streamer
│   │   └── routers/
│   │       ├── nodes.py        # CRUD nodes & SSH test
│   │       ├── services.py     # Catalog and allocations
│   │       ├── planner.py      # Plan validation and auto-optimizer
│   │       └── deploy.py       # Stack preview, live SSH deploy, zip export
│   ├── tests/
│   │   └── test_api.py         # End-to-end integration tests
│   ├── requirements.txt
│   └── run.py
├── frontend/
│   ├── src/
│   │   ├── components/
│   │   │   ├── Navbar.tsx
│   │   │   ├── TopologyView.tsx    # Interactive fleet map
│   │   │   ├── PlannerBoard.tsx    # Placement optimizer board
│   │   │   ├── NodeManager.tsx     # Node inventory & SSH diagnostics
│   │   │   ├── ServiceCatalog.tsx  # Catalog explorer
│   │   │   ├── DeployManager.tsx   # Stack generator & live terminal
│   │   │   └── ConflictAlerts.tsx
│   │   ├── api.ts
│   │   └── types.ts
│   └── vite.config.ts
├── start.py                    # Root single-command launcher
├── Dockerfile                  # Containerized image
├── docker-compose.yml          # Self-hosted stack
└── README.md
```
