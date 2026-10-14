# HomeOrch: Multi-Node Homelab Planner & Orchestrator

**HomeOrch** is an application designed to plan, optimize, deploy, and manage multi-node homelab infrastructure across mixed Linux and Windows WSL environments.

---

## 1. Fleet & Workload Architecture

```mermaid
graph TD
    UI["HomeOrch Web Dashboard (FastAPI + React/Tailwind)"]
    
    subgraph Fleet ["4 Homelab Nodes"]
        N1["Node 1: Ubuntu (Primary/Media Storage)"]
        N2["Node 2: Ubuntu (Database & Privacy Core)"]
        N3["Node 3: Pop!_OS (GPU Compute & Workstation)"]
        N4["Node 4: Windows WSL (Dev & Secondary Services)"]
    end

    UI -->|SSH / SFTP / Docker API| N1
    UI -->|SSH / SFTP / Docker API| N2
    UI -->|SSH / SFTP / Docker API| N3
    UI -->|SSH (WSL OpenSSH) / Docker API| N4

    subgraph ServiceCatalog ["Planned Workloads"]
        S_Media["Jellyfin + *arr Stack + Jellyseerr"]
        S_AI["LightRAG + SearXNG"]
        S_Data["PostgreSQL (pgvector)"]
        S_Mgmt["Portainer Server + Portainer Agents"]
    end
```

---

## 2. Core Capabilities

### A. Intelligent Placement Engine (The Planner)
- **Constraint-Aware Scheduling**:
  - **GPU Affinity**: Matches GPU-heavy workloads (Jellyfin transcoding, LightRAG LLM/embeddings) to nodes with Nvidia CUDA or Intel QuickSync.
  - **Storage Locality**: Locates high-I/O databases (PostgreSQL) and media storage on nodes with appropriate disk arrays or mount paths.
  - **Memory & CPU Budgets**: Prevents oversubscription by tracking RAM/CPU quotas across all 4 nodes.
  - **Port Collision Prevention**: Verifies that no two containers bind to the same host port on the same physical/virtual node.
- **Cross-Node Service Linking**: Automatically configures environment variables so that services spanning multiple nodes (e.g., Jellyseerr on Node 1 connecting to Jellyfin on Node 3 and Sonarr on Node 2) know each other's target IP and exposed ports.

### B. Pre-Seeded Service Catalog
1. **Media Stack**:
   - **Jellyfin**: Hardware transcoding config (VA-API / NVENC), volume mappings.
   - **Radarr & Sonarr**: Movie & TV management.
   - **Prowlarr**: Unified indexer manager with automated sync.
   - **Bazarr**: Subtitle automation.
   - **Jellyseerr**: Media discovery & request frontend.
   - **qBittorrent / Gluetun**: VPN-tunneled download manager.
2. **AI & Privacy / Search**:
   - **LightRAG**: Graph-based RAG service with Ollama / OpenAI backend and vector storage.
   - **SearXNG**: Private metasearch engine with Redis caching.
   - **Degoog / Privacy**: Vaultwarden (password vault), AdGuard Home (local DNS filtering).
3. **Data & Management**:
   - **PostgreSQL 16**: Pre-configured with persistent storage and optional `pgvector`.
   - **Portainer**: Portainer CE on Node 1, Portainer Edge/Docker Agents on Nodes 2, 3, and 4.
   - **Reverse Proxy**: Caddy / Nginx Proxy Manager for internal HTTPS domain routing.

### C. SSH & Docker Orchestration
- **Agentless SSH Engine**: Connects to Ubuntu, Pop!_OS, and Windows WSL OpenSSH.
- **Compose Generator**: Generates clean, production-grade `docker-compose.yml` and `.env` files per node.
- **Remote Lifecycle Management**: Pushes stacks to remote paths (e.g. `/opt/homelab/<service>` or `~/homelab/<service>`) and invokes `docker compose pull && docker compose up -d`.
- **Live Terminal & Metrics**: WebSocket streaming of deployment output and container health states.

---

## 3. Technology Stack

- **Backend**: Python 3.12, FastAPI, AsyncIO, Paramiko, Pydantic v2, SQLite.
- **Frontend**: Vite, React 18, Tailwind CSS, Lucide Icons, interactive Topology visualizer.
- **Packaging**: Self-contained web app with FastAPI serving the production frontend build. Single command to launch locally or run in Docker.
