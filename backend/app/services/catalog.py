from typing import List, Dict
from app.models import ServiceTemplate, PortMapping, VolumeMapping
from app.services import f1_race_replay, packs
from app.services.connector_catalog import BUILTIN_CONNECTORS

DEFAULT_CATALOG: List[ServiceTemplate] = [
    # --- MEDIA & STREAMING ---
    ServiceTemplate(
        id="jellyfin",
        name="Jellyfin",
        category="media",
        description="Open source media streaming server with hardware-accelerated transcoding (NVENC / Intel QuickSync / VA-API).",
        image="jellyfin/jellyfin:latest",
        default_ports=[PortMapping(host=8096, container=8096, protocol="tcp")],
        min_ram_mb=2048,
        min_cpu_cores=2.0,
        requires_gpu=False,
        preferred_gpu_type="any",
        storage_requirements=[
            VolumeMapping(host_path="./jellyfin/config", container_path="/config", mode="rw"),
            VolumeMapping(host_path="./jellyfin/cache", container_path="/cache", mode="rw"),
            VolumeMapping(host_path="/media/movies", container_path="/data/movies", mode="ro"),
            VolumeMapping(host_path="/media/tv", container_path="/data/tv", mode="ro"),
        ],
        env_variables={
            "JELLYFIN_PublishedServerUrl": "http://auto",
            "PUID": "1000",
            "PGID": "1000",
            "TZ": "Etc/UTC",
        },
        dependencies=[],
        docs_url="https://jellyfin.org/docs/",
        default_enabled=True,
    ),
    ServiceTemplate(
        id="jellyseerr",
        name="Seerr",
        category="media",
        description="Request management and media discovery tool for Jellyfin, Plex, and the *arr stack.",
        image="ghcr.io/seerr-team/seerr:latest",
        init=True,
        default_ports=[PortMapping(host=5055, container=5055, protocol="tcp")],
        min_ram_mb=512,
        min_cpu_cores=1.0,
        requires_gpu=False,
        storage_requirements=[
            VolumeMapping(host_path="./jellyseerr/config", container_path="/app/config", mode="rw"),
        ],
        env_variables={
            "LOG_LEVEL": "info",
            "PORT": "5055",
            "TZ": "Etc/UTC",
            "JELLYFIN_HOST": "{{service:jellyfin:url}}",
        },
        dependencies=["jellyfin"],
        docs_url="https://docs.seerr.dev/",
        default_enabled=True,
    ),

    # --- THE ARR STACK ---
    ServiceTemplate(
        id="gluetun",
        name="Gluetun VPN",
        category="privacy",
        description="VPN client gateway with a kill-switch. *arr services on the same node route all their traffic through it. Preset for ProtonVPN WireGuard: set WIREGUARD_PRIVATE_KEY as an env override.",
        image="qmcgaw/gluetun:latest",
        min_ram_mb=128,
        min_cpu_cores=0.25,
        requires_gpu=False,
        cap_add=["NET_ADMIN"],
        devices=["/dev/net/tun:/dev/net/tun"],
        storage_requirements=[
            VolumeMapping(host_path="./gluetun", container_path="/gluetun", mode="rw"),
        ],
        env_variables={
            "VPN_SERVICE_PROVIDER": "protonvpn",
            "VPN_TYPE": "wireguard",
            "WIREGUARD_PRIVATE_KEY": "",
            "SERVER_COUNTRIES": "Netherlands",
            "PORT_FORWARD_ONLY": "on",
            "VPN_PORT_FORWARDING": "on",
            # Lets the *arrs reach Jellyfin and other LAN hosts outside the tunnel.
            "FIREWALL_OUTBOUND_SUBNETS": "192.168.0.0/16,10.0.0.0/8,172.16.0.0/12",
            "TZ": "Etc/UTC",
        },
        dependencies=[],
        docs_url="https://github.com/qdm12/gluetun-wiki",
        default_enabled=False,
    ),
    ServiceTemplate(
        id="radarr",
        name="Radarr",
        category="arr",
        description="Movie collection manager, watchlist automation, and Usenet/BitTorrent downloader coordinator.",
        image="lscr.io/linuxserver/radarr:latest",
        default_ports=[PortMapping(host=7878, container=7878, protocol="tcp")],
        min_ram_mb=512,
        min_cpu_cores=0.5,
        requires_gpu=False,
        storage_requirements=[
            VolumeMapping(host_path="./radarr/config", container_path="/config", mode="rw"),
            VolumeMapping(host_path="/media/movies", container_path="/movies", mode="rw"),
            VolumeMapping(host_path="/media/downloads", container_path="/downloads", mode="rw"),
        ],
        env_variables={
            "PUID": "1000",
            "PGID": "1000",
            "TZ": "Etc/UTC",
        },
        network_via="gluetun",
        dependencies=["prowlarr"],
        docs_url="https://wiki.servarr.com/radarr",
        default_enabled=True,
    ),
    ServiceTemplate(
        id="sonarr",
        name="Sonarr",
        category="arr",
        description="TV show episode management, season tracking, and automatic downloader integration.",
        image="lscr.io/linuxserver/sonarr:latest",
        default_ports=[PortMapping(host=8989, container=8989, protocol="tcp")],
        min_ram_mb=512,
        min_cpu_cores=0.5,
        requires_gpu=False,
        storage_requirements=[
            VolumeMapping(host_path="./sonarr/config", container_path="/config", mode="rw"),
            VolumeMapping(host_path="/media/tv", container_path="/tv", mode="rw"),
            VolumeMapping(host_path="/media/downloads", container_path="/downloads", mode="rw"),
        ],
        env_variables={
            "PUID": "1000",
            "PGID": "1000",
            "TZ": "Etc/UTC",
        },
        network_via="gluetun",
        dependencies=["prowlarr"],
        docs_url="https://wiki.servarr.com/sonarr",
        default_enabled=True,
    ),
    ServiceTemplate(
        id="prowlarr",
        name="Prowlarr",
        category="arr",
        description="Indexer manager and proxy that integrates seamlessly with Radarr, Sonarr, and Lidarr.",
        image="lscr.io/linuxserver/prowlarr:latest",
        default_ports=[PortMapping(host=9696, container=9696, protocol="tcp")],
        min_ram_mb=384,
        min_cpu_cores=0.5,
        requires_gpu=False,
        storage_requirements=[
            VolumeMapping(host_path="./prowlarr/config", container_path="/config", mode="rw"),
        ],
        env_variables={
            "PUID": "1000",
            "PGID": "1000",
            "TZ": "Etc/UTC",
        },
        network_via="gluetun",
        dependencies=[],
        docs_url="https://wiki.servarr.com/prowlarr",
        default_enabled=True,
    ),
    ServiceTemplate(
        id="bazarr",
        name="Bazarr",
        category="arr",
        description="Companion application to Sonarr and Radarr that automatically fetches subtitles in your preferred languages.",
        image="lscr.io/linuxserver/bazarr:latest",
        default_ports=[PortMapping(host=6767, container=6767, protocol="tcp")],
        min_ram_mb=384,
        min_cpu_cores=0.5,
        requires_gpu=False,
        storage_requirements=[
            VolumeMapping(host_path="./bazarr/config", container_path="/config", mode="rw"),
            VolumeMapping(host_path="/media/movies", container_path="/movies", mode="rw"),
            VolumeMapping(host_path="/media/tv", container_path="/tv", mode="rw"),
        ],
        env_variables={
            "PUID": "1000",
            "PGID": "1000",
            "TZ": "Etc/UTC",
        },
        network_via="gluetun",
        dependencies=["radarr", "sonarr"],
        docs_url="https://wiki.bazarr.media/",
        default_enabled=True,
    ),
    ServiceTemplate(
        id="qbittorrent",
        name="qBittorrent",
        category="arr",
        description="High-performance BitTorrent client with Web UI for managing download queues.",
        image="lscr.io/linuxserver/qbittorrent:latest",
        default_ports=[
            PortMapping(host=8085, container=8080, protocol="tcp"),
            PortMapping(host=6881, container=6881, protocol="tcp"),
            PortMapping(host=6881, container=6881, protocol="udp"),
        ],
        min_ram_mb=512,
        min_cpu_cores=0.5,
        requires_gpu=False,
        storage_requirements=[
            VolumeMapping(host_path="./qbittorrent/config", container_path="/config", mode="rw"),
            VolumeMapping(host_path="/media/downloads", container_path="/downloads", mode="rw"),
        ],
        env_variables={
            "PUID": "1000",
            "PGID": "1000",
            "TZ": "Etc/UTC",
            "WEBUI_PORT": "8080",
        },
        network_via="gluetun",
        dependencies=[],
        docs_url="https://www.qbittorrent.org/",
        default_enabled=True,
    ),

    # --- LOCAL LLMs ---
    ServiceTemplate(
        id="ollama",
        name="Ollama",
        category="llm",
        description="Run open-weight LLMs (Llama, Qwen, Mistral, Gemma...) locally with an OpenAI-compatible API. Models are managed from the AI Lab tab.",
        image="ollama/ollama:latest",
        default_ports=[PortMapping(host=11434, container=11434, protocol="tcp")],
        min_ram_mb=8192,
        min_cpu_cores=4.0,
        requires_gpu=False,
        preferred_gpu_type="nvidia",
        gpu_count=-1,
        storage_requirements=[
            VolumeMapping(host_path="./ollama", container_path="/root/.ollama", mode="rw"),
        ],
        env_variables={
            "OLLAMA_HOST": "0.0.0.0",
            "OLLAMA_KEEP_ALIVE": "10m",
        },
        dependencies=[],
        docs_url="https://github.com/ollama/ollama/blob/main/docs/docker.md",
        default_enabled=True,
        api_kind="ollama",
    ),
    ServiceTemplate(
        id="open-webui",
        name="Open WebUI",
        category="llm",
        description="ChatGPT-style web interface for your local Ollama / OpenAI-compatible models, with RAG and multi-user support.",
        image="ghcr.io/open-webui/open-webui:main",
        default_ports=[PortMapping(host=3080, container=8080, protocol="tcp")],
        min_ram_mb=1024,
        min_cpu_cores=1.0,
        storage_requirements=[
            VolumeMapping(host_path="./open-webui", container_path="/app/backend/data", mode="rw"),
        ],
        env_variables={
            "OLLAMA_BASE_URL": "{{service:ollama:url}}",
            "WEBUI_SECRET_KEY": "{{secret:open_webui_secret}}",
        },
        dependencies=["ollama"],
        docs_url="https://docs.openwebui.com/",
        default_enabled=True,
    ),
    ServiceTemplate(
        id="vllm",
        name="vLLM (OpenAI API)",
        category="llm",
        description="High-throughput GPU inference server for Hugging Face models with an OpenAI-compatible API. Edit the --model argument to choose a model.",
        image="vllm/vllm-openai:latest",
        default_ports=[PortMapping(host=8001, container=8000, protocol="tcp")],
        min_ram_mb=16384,
        min_cpu_cores=4.0,
        requires_gpu=True,
        preferred_gpu_type="nvidia",
        gpu_count=-1,
        min_vram_mb=16000,
        storage_requirements=[
            VolumeMapping(host_path="./huggingface", container_path="/root/.cache/huggingface", mode="rw"),
        ],
        env_variables={
            "HUGGING_FACE_HUB_TOKEN": "",
        },
        command=["--model", "Qwen/Qwen2.5-7B-Instruct", "--gpu-memory-utilization", "0.90"],
        ipc="host",
        dependencies=[],
        docs_url="https://docs.vllm.ai/en/latest/deployment/docker.html",
        default_enabled=False,
        api_kind="openai",
    ),
    ServiceTemplate(
        id="llama-cpp",
        name="llama.cpp Server (router)",
        category="llm",
        description="llama-server in router mode: serves every GGUF in its models folder and cache, loading and unloading them on demand behind one OpenAI-compatible API. Pull, load and unload models from the AI Lab tab. The CUDA / ROCm / Intel SYCL / CPU image is picked from the node's GPU.",
        image="ghcr.io/ggml-org/llama.cpp:server",
        gpu_images={
            "nvidia": "ghcr.io/ggml-org/llama.cpp:server-cuda",
            "amd": "ghcr.io/ggml-org/llama.cpp:server-rocm",
            "intel": "ghcr.io/ggml-org/llama.cpp:server-intel",
        },
        default_ports=[PortMapping(host=8090, container=8080, protocol="tcp")],
        min_ram_mb=8192,
        min_cpu_cores=4.0,
        preferred_gpu_type="any",
        gpu_count=-1,
        storage_requirements=[
            VolumeMapping(host_path="./llama-cpp/models", container_path="/models", mode="rw"),
            VolumeMapping(host_path="./llama-cpp/cache", container_path="/cache", mode="rw"),
        ],
        # llama-server reads LLAMA_ARG_* like its CLI flags; env keeps them overridable per allocation.
        env_variables={
            "LLAMA_ARG_HOST": "0.0.0.0",
            "LLAMA_ARG_PORT": "8080",
            "LLAMA_ARG_MODELS_DIR": "/models",
            "LLAMA_ARG_MODELS_MAX": "1",
            "LLAMA_CACHE": "/cache",
        },
        dependencies=[],
        docs_url="https://github.com/ggml-org/llama.cpp/tree/master/tools/server",
        default_enabled=False,
        api_kind="llamacpp",
    ),

    # --- AI AGENTS (managed from the Agents tab) ---
    ServiceTemplate(
        id="hermes-agent",
        name="Hermes Agent",
        category="ai",
        description="Nous Research's self-improving agent with memory, skills and tools. HomeOrch talks to its OpenAI-compatible gateway (8642); the web dashboard (9119) signs in as 'admin' with the password shown in the Agents tab. Pick its model from the Agents tab.",
        image="nousresearch/hermes-agent:stable",
        command=["gateway", "run"],
        default_ports=[
            PortMapping(host=8642, container=8642, protocol="tcp"),
            PortMapping(host=9119, container=9119, protocol="tcp"),
        ],
        min_ram_mb=2048,
        min_cpu_cores=1.0,
        shm_size="1g",
        storage_requirements=[
            VolumeMapping(host_path="./hermes-agent", container_path="/opt/data", mode="rw"),
        ],
        env_variables={
            "API_SERVER_ENABLED": "true",
            "API_SERVER_HOST": "0.0.0.0",
            "API_SERVER_KEY": "{{secret:hermes_api_key}}",
            "HERMES_DASHBOARD": "1",
            "HERMES_DASHBOARD_BASIC_AUTH_USERNAME": "admin",
            "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD": "{{secret:hermes_dashboard_password}}",
            "TZ": "Etc/UTC",
        },
        dependencies=[],
        docs_url="https://hermes-agent.nousresearch.com/docs/user-guide/docker",
        default_enabled=True,
        always_on=True,
    ),
    ServiceTemplate(
        id="pi-agent",
        name="Pi Coding Agent",
        category="ai",
        description="The pi coding agent in a sandbox container. HomeOrch runs it on demand from the Agents tab; it can only touch the ./pi-agent/workspace folder. Installs pi on first start, so give it a minute.",
        image="node:22-bookworm-slim",
        command=[
            "sh", "-c",
            "command -v pi >/dev/null 2>&1 || "
            "(apt-get update && apt-get install -y --no-install-recommends git ca-certificates curl ripgrep "
            "&& rm -rf /var/lib/apt/lists/* "
            "&& npm install -g --ignore-scripts @earendil-works/pi-coding-agent); "
            "exec sleep infinity",
        ],
        init=True,
        min_ram_mb=1024,
        min_cpu_cores=1.0,
        storage_requirements=[
            VolumeMapping(host_path="./pi-agent/config", container_path="/root/.pi", mode="rw"),
            VolumeMapping(host_path="./pi-agent/workspace", container_path="/workspace", mode="rw"),
        ],
        env_variables={
            "PI_SKIP_VERSION_CHECK": "1",
            "PI_TELEMETRY": "0",
            "TZ": "Etc/UTC",
        },
        dependencies=[],
        docs_url="https://pi.dev/docs/latest",
        default_enabled=True,
    ),

    # --- AI APPS & SEARCH ---
    ServiceTemplate(
        id="lightrag",
        name="LightRAG",
        category="ai",
        description="Fast and light Graph-based Retrieval-Augmented Generation (RAG) server, wired to Ollama for LLM/embeddings and PostgreSQL for storage.",
        image="ghcr.io/hkuds/lightrag:latest",
        default_ports=[PortMapping(host=9621, container=9621, protocol="tcp")],
        min_ram_mb=2048,
        min_cpu_cores=1.0,
        storage_requirements=[
            VolumeMapping(host_path="./lightrag/rag_storage", container_path="/app/data/rag_storage", mode="rw"),
            VolumeMapping(host_path="./lightrag/inputs", container_path="/app/data/inputs", mode="rw"),
        ],
        env_variables={
            "HOST": "0.0.0.0",
            "PORT": "9621",
            "LLM_BINDING": "ollama",
            "LLM_BINDING_HOST": "{{service:ollama:url}}",
            "LLM_MODEL": "qwen2.5:7b",
            "EMBEDDING_BINDING": "ollama",
            "EMBEDDING_BINDING_HOST": "{{service:ollama:url}}",
            "EMBEDDING_MODEL": "nomic-embed-text:latest",
            "EMBEDDING_DIM": "768",
            "POSTGRES_HOST": "{{service:postgresql:host}}",
            "POSTGRES_PORT": "{{service:postgresql:port}}",
            "POSTGRES_USER": "homelab",
            "POSTGRES_PASSWORD": "{{secret:postgres_password}}",
            "POSTGRES_DATABASE": "homelab_db",
        },
        dependencies=["ollama", "postgresql"],
        docs_url="https://github.com/HKUDS/LightRAG",
        default_enabled=True,
    ),
    ServiceTemplate(
        id="searxng",
        name="SearXNG",
        category="privacy",
        description="Private, hackable, zero-tracking metasearch engine combining results from dozens of engines.",
        image="searxng/searxng:latest",
        default_ports=[PortMapping(host=8088, container=8080, protocol="tcp")],
        min_ram_mb=512,
        min_cpu_cores=1.0,
        requires_gpu=False,
        storage_requirements=[
            VolumeMapping(host_path="./searxng", container_path="/etc/searxng", mode="rw"),
        ],
        env_variables={
            "SEARXNG_BASE_URL": "http://{{node:host}}:{{self:port:8080}}/",
            "SEARXNG_SECRET": "{{secret:searxng_secret}}",
        },
        dependencies=[],
        docs_url="https://docs.searxng.org/",
        default_enabled=True,
    ),

    # --- ML TRAINING & EXPERIMENTS ---
    ServiceTemplate(
        id="jupyterlab",
        name="JupyterLab (PyTorch + CUDA)",
        category="ml",
        description="GPU-enabled JupyterLab with PyTorch for interactive experiments, notebooks and fine-tuning.",
        image="quay.io/jupyter/pytorch-notebook:cuda12-latest",
        default_ports=[PortMapping(host=8888, container=8888, protocol="tcp")],
        min_ram_mb=4096,
        min_cpu_cores=2.0,
        preferred_gpu_type="nvidia",
        gpu_count=-1,
        storage_requirements=[
            VolumeMapping(host_path="./jupyter/work", container_path="/home/jovyan/work", mode="rw"),
        ],
        env_variables={
            "JUPYTER_TOKEN": "{{secret:jupyter_token}}",
        },
        shm_size="8g",
        dependencies=[],
        docs_url="https://jupyter-docker-stacks.readthedocs.io/",
        default_enabled=False,
    ),
    ServiceTemplate(
        id="mlflow",
        name="MLflow Tracking Server",
        category="ml",
        description="Experiment tracking, model registry and artifact store for your training runs.",
        image="ghcr.io/mlflow/mlflow:latest",
        default_ports=[PortMapping(host=5000, container=5000, protocol="tcp")],
        min_ram_mb=512,
        min_cpu_cores=0.5,
        storage_requirements=[
            VolumeMapping(host_path="./mlflow", container_path="/mlflow", mode="rw"),
        ],
        command=[
            "mlflow", "server", "--host", "0.0.0.0", "--port", "5000",
            "--backend-store-uri", "sqlite:////mlflow/mlflow.db",
            "--artifacts-destination", "/mlflow/artifacts",
        ],
        dependencies=[],
        docs_url="https://mlflow.org/docs/latest/tracking.html",
        default_enabled=False,
        always_on=True,
    ),

    # --- DATABASE & CORE ---
    ServiceTemplate(
        id="postgresql",
        name="PostgreSQL Server (pgvector)",
        category="database",
        description="High-performance SQL database with pgvector extension for LLM embeddings and app storage.",
        image="pgvector/pgvector:pg16",
        default_ports=[PortMapping(host=5432, container=5432, protocol="tcp")],
        min_ram_mb=1024,
        min_cpu_cores=1.0,
        requires_gpu=False,
        storage_requirements=[
            VolumeMapping(host_path="./postgres/data", container_path="/var/lib/postgresql/data", mode="rw"),
        ],
        env_variables={
            "POSTGRES_USER": "homelab",
            "POSTGRES_PASSWORD": "{{secret:postgres_password}}",
            "POSTGRES_DB": "homelab_db",
        },
        dependencies=[],
        docs_url="https://www.postgresql.org/docs/",
        default_enabled=True,
        always_on=True,
    ),
    ServiceTemplate(
        id="qdrant",
        name="Qdrant Vector DB",
        category="database",
        description="High-performance vector database for embeddings, semantic search and RAG pipelines.",
        image="qdrant/qdrant:latest",
        default_ports=[
            PortMapping(host=6333, container=6333, protocol="tcp"),
            PortMapping(host=6334, container=6334, protocol="tcp"),
        ],
        min_ram_mb=1024,
        min_cpu_cores=1.0,
        storage_requirements=[
            VolumeMapping(host_path="./qdrant", container_path="/qdrant/storage", mode="rw"),
        ],
        env_variables={},
        dependencies=[],
        docs_url="https://qdrant.tech/documentation/",
        default_enabled=False,
        always_on=True,
    ),

    # --- PRIVACY & DEGOOG ---
    ServiceTemplate(
        id="vaultwarden",
        name="Vaultwarden",
        category="privacy",
        description="Lightweight Bitwarden-compatible password manager server in Rust (Degoog / privacy essential).",
        image="vaultwarden/server:latest",
        default_ports=[PortMapping(host=8082, container=80, protocol="tcp")],
        min_ram_mb=256,
        min_cpu_cores=0.5,
        requires_gpu=False,
        storage_requirements=[
            VolumeMapping(host_path="./vaultwarden/data", container_path="/data", mode="rw"),
        ],
        env_variables={
            "SIGNUPS_ALLOWED": "true",
            "WEBSOCKET_ENABLED": "true",
        },
        dependencies=[],
        docs_url="https://github.com/dani-garcia/vaultwarden",
        default_enabled=True,
        always_on=True,
    ),
    ServiceTemplate(
        id="adguardhome",
        name="AdGuard Home",
        category="privacy",
        description="Network-wide ad-blocking and privacy tracking sinkhole with encrypted DNS support.",
        image="adguard/adguardhome:latest",
        default_ports=[
            PortMapping(host=53, container=53, protocol="udp"),
            PortMapping(host=3000, container=3000, protocol="tcp"),
            PortMapping(host=80, container=80, protocol="tcp"),
        ],
        min_ram_mb=256,
        min_cpu_cores=0.5,
        requires_gpu=False,
        storage_requirements=[
            VolumeMapping(host_path="./adguard/work", container_path="/opt/adguardhome/work", mode="rw"),
            VolumeMapping(host_path="./adguard/conf", container_path="/opt/adguardhome/conf", mode="rw"),
        ],
        env_variables={},
        dependencies=[],
        docs_url="https://adguard.com/en/adguard-home/overview.html",
        default_enabled=False,
        always_on=True,
    ),

    # --- ACCESS ---
    ServiceTemplate(
        id="caddy",
        name="Caddy (HTTPS names)",
        category="proxy",
        description="Reverse proxy that gives every service a name such as jellyfin.home.arpa with HTTPS. "
                    "HomeOrch writes its Caddyfile from the Access tab; put it on an always-on machine.",
        image="caddy:2",
        default_ports=[
            PortMapping(host=80, container=80, protocol="tcp"),
            PortMapping(host=443, container=443, protocol="tcp"),
            PortMapping(host=443, container=443, protocol="udp"),
        ],
        min_ram_mb=64,
        min_cpu_cores=0.25,
        storage_requirements=[
            VolumeMapping(host_path="./caddy/conf", container_path="/etc/caddy", mode="rw"),
            VolumeMapping(host_path="./caddy/data", container_path="/data", mode="rw"),
            VolumeMapping(host_path="./caddy/config", container_path="/config", mode="rw"),
        ],
        # The conf folder starts empty, so give Caddy a placeholder until the Access tab writes the real one.
        command=[
            "sh", "-c",
            "[ -s /etc/caddy/Caddyfile ] || printf ':80 {\\n\\trespond \"Caddy is up. Apply names from HomeOrch > Access.\"\\n}\\n'"
            " > /etc/caddy/Caddyfile; exec caddy run --config /etc/caddy/Caddyfile --adapter caddyfile",
        ],
        env_variables={},
        dependencies=[],
        docs_url="https://caddyserver.com/docs/caddyfile",
        default_enabled=False,
        always_on=True,
    ),

    # --- MONITORING ---
    ServiceTemplate(
        id="uptime-kuma",
        name="Uptime Kuma",
        category="monitoring",
        description="Self-hosted uptime monitoring with status pages and notifications for every service in your homelab.",
        image="louislam/uptime-kuma:1",
        default_ports=[PortMapping(host=3001, container=3001, protocol="tcp")],
        min_ram_mb=256,
        min_cpu_cores=0.25,
        storage_requirements=[
            VolumeMapping(host_path="./uptime-kuma", container_path="/app/data", mode="rw"),
        ],
        env_variables={},
        dependencies=[],
        docs_url="https://github.com/louislam/uptime-kuma/wiki",
        default_enabled=False,
        always_on=True,
    ),

    # --- MANAGEMENT (PORTAINER) ---
    ServiceTemplate(
        id="portainer-server",
        name="Portainer CE (Server)",
        category="management",
        description="Centralized Web UI for Docker container, image, network, and volume orchestration.",
        image="portainer/portainer-ce:latest",
        default_ports=[
            PortMapping(host=9000, container=9000, protocol="tcp"),
            PortMapping(host=9443, container=9443, protocol="tcp"),
        ],
        min_ram_mb=256,
        min_cpu_cores=0.5,
        requires_gpu=False,
        storage_requirements=[
            VolumeMapping(host_path="/var/run/docker.sock", container_path="/var/run/docker.sock", mode="rw"),
            VolumeMapping(host_path="./portainer/data", container_path="/data", mode="rw"),
        ],
        env_variables={},
        dependencies=[],
        docs_url="https://docs.portainer.io/",
        default_enabled=True,
    ),
    ServiceTemplate(
        id="portainer-agent",
        name="Portainer Agent",
        category="management",
        description="Lightweight agent deployed on worker nodes to connect them into the central Portainer CE.",
        image="portainer/agent:latest",
        default_ports=[PortMapping(host=9001, container=9001, protocol="tcp")],
        min_ram_mb=128,
        min_cpu_cores=0.25,
        requires_gpu=False,
        storage_requirements=[
            VolumeMapping(host_path="/var/run/docker.sock", container_path="/var/run/docker.sock", mode="rw"),
            VolumeMapping(host_path="/var/lib/docker/volumes", container_path="/var/lib/docker/volumes", mode="rw"),
        ],
        env_variables={},
        dependencies=[],
        docs_url="https://docs.portainer.io/admin/environments/add/agent",
        default_enabled=True,
    ),

    # --- HOME AUTOMATION ---
    ServiceTemplate(
        id="mosquitto",
        name="Mosquitto",
        category="home",
        description="MQTT broker for Home Assistant and bridges like govee2mqtt. Login: user 'homeorch', password = the mqtt_password secret.",
        image="eclipse-mosquitto:2",
        default_ports=[PortMapping(host=1883, container=1883, protocol="tcp")],
        min_ram_mb=64,
        min_cpu_cores=0.25,
        storage_requirements=[
            VolumeMapping(host_path="./mosquitto/data", container_path="/mosquitto/data", mode="rw"),
        ],
        env_variables={"MQTT_PASSWORD": "{{secret:mqtt_password}}"},
        # Without a config the image only listens on localhost, so write one with password auth on start.
        command=[
            "sh", "-c",
            'mosquitto_passwd -b -c /mosquitto/data/passwd homeorch "$MQTT_PASSWORD"'
            " && printf 'listener 1883\\npassword_file /mosquitto/data/passwd\\npersistence true\\n"
            "persistence_location /mosquitto/data/\\n' > /mosquitto/data/mosquitto.conf"
            " && chown -R mosquitto:mosquitto /mosquitto/data && chmod 0700 /mosquitto/data/passwd"
            " && exec mosquitto -c /mosquitto/data/mosquitto.conf",
        ],
        dependencies=[],
        docs_url="https://mosquitto.org/documentation/",
        default_enabled=False,
        always_on=True,
    ),
    ServiceTemplate(
        id="govee2mqtt",
        name="govee2mqtt",
        category="home",
        description="Bridges Govee lights and sensors (e.g. the H5179 thermometer) to Home Assistant over MQTT. Uses only the Govee Platform API: fill in GOVEE_API_KEY.",
        image="ghcr.io/wez/govee2mqtt:latest",
        default_ports=[PortMapping(host=8056, container=8056, protocol="tcp")],
        min_ram_mb=128,
        min_cpu_cores=0.25,
        storage_requirements=[
            VolumeMapping(host_path="./govee2mqtt/data", container_path="/data", mode="rw"),
        ],
        env_variables={
            # Platform API key only: no Govee account email/password, so the IoT cloud login stays off.
            "GOVEE_API_KEY": "",
            "GOVEE_MQTT_HOST": "{{service:mosquitto:host}}",
            "GOVEE_MQTT_PORT": "{{service:mosquitto:port}}",
            "GOVEE_MQTT_USER": "homeorch",
            "GOVEE_MQTT_PASSWORD": "{{secret:mqtt_password}}",
            "GOVEE_CACHE_DIR": "/data",
            "GOVEE_TEMPERATURE_SCALE": "C",
            "TZ": "Etc/UTC",
        },
        dependencies=["mosquitto"],
        docs_url="https://github.com/wez/govee2mqtt/blob/main/docs/DOCKER.md",
        default_enabled=False,
        always_on=True,
    ),
    f1_race_replay.TEMPLATE,
    *packs.TEMPLATES,
]

for _template in DEFAULT_CATALOG:
    _template.connector = BUILTIN_CONNECTORS.get(_template.id)

BUILTIN_IDS = {t.id for t in DEFAULT_CATALOG}
# Built-in ids that arrived after people could already save custom services under them (pack
# members). A custom service saved earlier under one of these keeps its id and wins over the
# built-in, so an existing setup isn't silently replaced.
LATE_BUILTIN_IDS = set(packs.PACK_MEMBER_IDS)


def get_builtin_catalog() -> List[ServiceTemplate]:
    return [t.model_copy(deep=True) for t in DEFAULT_CATALOG]


def merge_catalog(custom: List[ServiceTemplate]) -> List[ServiceTemplate]:
    """Built-in templates followed by user-defined ones (which may not shadow built-ins, except
    an older custom service under a pack member's id: see LATE_BUILTIN_IDS)."""
    kept = {t.id for t in custom if t.id in LATE_BUILTIN_IDS}
    catalog = [t for t in get_builtin_catalog() if t.id not in kept]
    catalog.extend(t for t in custom if t.id not in BUILTIN_IDS or t.id in kept)
    return catalog


def catalog_map(catalog: List[ServiceTemplate]) -> Dict[str, ServiceTemplate]:
    return {s.id: s for s in catalog}
