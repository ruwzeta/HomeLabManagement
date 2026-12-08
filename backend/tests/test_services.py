"""Unit tests for compose generation, planning, parsing and streaming."""
import threading
import time

import yaml

from app.models import Job, Node, ServiceAllocation, VolumeMapping
from app.services.catalog import catalog_map, get_builtin_catalog
from app.services.compose_gen import RenderContext, generate_node_compose
from app.services.docker_ops import (
    DockerError,
    parse_discovery,
    parse_metrics,
    validate_container_ref,
)
from app.services.jobs import build_run_command
from app.services.planner import (
    NodeObservation,
    ObservedContainer,
    PlacementContext,
    auto_optimize_plan,
    match_service,
    optimize_placement,
    parse_docker_ports,
    validate_plan,
)

import pytest


def _node(id, **kw):
    defaults = dict(name=id, hostname=f"10.0.0.{len(id)}", cpu_cores=8, ram_gb=32)
    defaults.update(kw)
    return Node(id=id, **defaults)


GPU = _node("gpu", hostname="10.0.0.10", has_gpu=True, gpu_vendor="nvidia", gpu_count=1,
            gpu_info="RTX 4070", gpu_vram_gb=12, ram_gb=64)
MEDIA = _node("media", hostname="10.0.0.11", has_gpu=True, gpu_vendor="intel", gpu_count=1, gpu_info="UHD 770")
CORE = _node("core", hostname="10.0.0.12", ram_gb=16)
WSL = _node("wsl", hostname="10.0.0.13", os_type="windows_wsl", ram_gb=16)


def _ctx(placements, secrets=None, nodes=(GPU, MEDIA, CORE, WSL)):
    catalog = catalog_map(get_builtin_catalog())
    allocs = [ServiceAllocation(service_id=s, node_id=n, enabled=True) for s, n in placements.items()]
    return RenderContext(nodes=list(nodes), allocations=allocs, catalog=catalog, secrets=secrets or {})


def _services(compose_yaml):
    return yaml.safe_load(compose_yaml)["services"]


def test_same_node_links_use_container_network():
    ctx = _ctx({"ollama": "gpu", "open-webui": "gpu"}, secrets={"open_webui_secret": "abc"})
    compose, env, warnings = generate_node_compose(GPU, ctx)
    webui_env = _services(compose)["open-webui"]["environment"]
    assert "OLLAMA_BASE_URL=http://ollama:11434" in webui_env
    assert warnings == []


def test_cross_node_links_use_node_ip_and_host_port():
    ctx = _ctx({"ollama": "gpu", "postgresql": "core", "lightrag": "media"},
               secrets={"postgres_password": "pw"})
    ctx.allocations[1].port_overrides = {5432: 15432}
    compose, env, _ = generate_node_compose(MEDIA, ctx)
    lightrag_env = _services(compose)["lightrag"]["environment"]
    assert "LLM_BINDING_HOST=http://10.0.0.10:11434" in lightrag_env
    assert "POSTGRES_HOST=10.0.0.12" in lightrag_env
    assert "POSTGRES_PORT=15432" in lightrag_env


def test_secrets_go_to_env_file_not_yaml():
    ctx = _ctx({"postgresql": "core"}, secrets={"postgres_password": "super-secret-value"})
    compose, env, _ = generate_node_compose(CORE, ctx)
    assert "super-secret-value" not in compose
    assert "POSTGRES_PASSWORD=${SECRET_POSTGRES_PASSWORD}" in _services(compose)["postgresql"]["environment"]
    assert "SECRET_POSTGRES_PASSWORD=super-secret-value" in env


def test_literal_dollar_is_escaped():
    ctx = _ctx({"postgresql": "core"}, secrets={"postgres_password": "x"})
    ctx.allocations[0].env_overrides = {"POSTGRES_USER": "us$er"}
    compose, _, _ = generate_node_compose(CORE, ctx)
    assert "POSTGRES_USER=us$$er" in _services(compose)["postgresql"]["environment"]


def test_govee2mqtt_shares_the_mosquitto_password():
    ctx = _ctx({"mosquitto": "core", "govee2mqtt": "core"}, secrets={"mqtt_password": "pw"})
    compose, env, warnings = generate_node_compose(CORE, ctx)
    services = _services(compose)
    assert "GOVEE_MQTT_HOST=mosquitto" in services["govee2mqtt"]["environment"]
    assert "GOVEE_MQTT_PORT=1883" in services["govee2mqtt"]["environment"]
    assert "GOVEE_MQTT_PASSWORD=${SECRET_MQTT_PASSWORD}" in services["govee2mqtt"]["environment"]
    # Platform API key only; no Govee account login.
    assert not any(e.startswith(("GOVEE_EMAIL=", "GOVEE_PASSWORD=")) for e in services["govee2mqtt"]["environment"])
    assert "MQTT_PASSWORD=${SECRET_MQTT_PASSWORD}" in services["mosquitto"]["environment"]
    # The shell must see $MQTT_PASSWORD, not compose interpolation.
    assert '"$$MQTT_PASSWORD"' in services["mosquitto"]["command"][2]
    assert env.count("SECRET_MQTT_PASSWORD=pw") == 1 and warnings == []


def test_unresolved_link_warns():
    ctx = _ctx({"open-webui": "core"}, secrets={"open_webui_secret": "x"})
    _, _, warnings = generate_node_compose(CORE, ctx)
    assert any("ollama" in w for w in warnings)


def test_gpu_passthrough_by_vendor():
    ctx = _ctx({"ollama": "gpu", "jellyfin": "media", "postgresql": "core"}, secrets={"postgres_password": "x"})
    ollama = _services(generate_node_compose(GPU, ctx)[0])["ollama"]
    devices = ollama["deploy"]["resources"]["reservations"]["devices"][0]
    assert devices["driver"] == "nvidia" and devices["count"] == "all"

    jellyfin = _services(generate_node_compose(MEDIA, ctx)[0])["jellyfin"]
    assert jellyfin["devices"] == ["/dev/dri:/dev/dri"]

    pg = _services(generate_node_compose(CORE, ctx)[0])["postgresql"]
    assert "deploy" not in pg and "devices" not in pg


def test_arr_stack_routes_through_vpn_gateway():
    ctx = _ctx({"gluetun": "media", "radarr": "media", "qbittorrent": "media", "jellyfin": "media",
                "jellyseerr": "media", "sonarr": "core"})
    yaml_str, _, warnings = generate_node_compose(MEDIA, ctx)
    svcs = _services(yaml_str)
    assert svcs["gluetun"]["cap_add"] == ["NET_ADMIN"]
    assert svcs["gluetun"]["devices"] == ["/dev/net/tun:/dev/net/tun"]
    assert svcs["radarr"]["network_mode"] == "service:gluetun" and "networks" not in svcs["radarr"]
    assert "ports" not in svcs["radarr"]
    assert {"7878:7878", "8085:8080"} <= set(svcs["gluetun"]["ports"])
    assert "network_mode" not in svcs["jellyfin"] and "network_mode" not in svcs["jellyseerr"]
    # Without a gateway on its node, sonarr runs normally but the user is warned.
    core_yaml, _, core_warnings = generate_node_compose(CORE, ctx)
    assert "network_mode" not in _services(core_yaml)["sonarr"]
    assert any("not routed through Gluetun" in w for w in core_warnings)
    assert not any("not routed" in w for w in warnings)


def test_seerr_keeps_existing_service_and_config_mount():
    ctx = _ctx({"jellyseerr": "media"})
    svc = _services(generate_node_compose(MEDIA, ctx)[0])["jellyseerr"]
    assert svc["image"] == "ghcr.io/seerr-team/seerr:latest"
    assert svc["init"] is True
    assert svc["ports"] == ["5055:5055"]
    assert "./jellyseerr/config:/app/config:rw" in svc["volumes"]


def test_vllm_command_and_ipc():
    ctx = _ctx({"vllm": "gpu"})
    vllm = _services(generate_node_compose(GPU, ctx)[0])["vllm"]
    assert vllm["ipc"] == "host"
    assert "--model" in vllm["command"]


def test_llama_cpp_image_follows_node_gpu():
    amd = _node("amd", hostname="10.0.0.20", has_gpu=True, gpu_vendor="amd", gpu_count=1)
    nodes = (GPU, MEDIA, CORE, amd)
    expected = [(GPU, "server-cuda"), (MEDIA, "server-intel"), (amd, "server-rocm"), (CORE, "server")]
    for node, tag in expected:
        svc = _services(generate_node_compose(node, _ctx({"llama-cpp": node.id}, nodes=nodes))[0])["llama-cpp"]
        assert svc["image"] == f"ghcr.io/ggml-org/llama.cpp:{tag}", node.id
        assert "LLAMA_ARG_MODELS_DIR=/models" in svc["environment"]
    cpu = _services(generate_node_compose(CORE, _ctx({"llama-cpp": "core"}))[0])["llama-cpp"]
    assert "deploy" not in cpu and "devices" not in cpu


def test_planner_places_by_hardware():
    nodes = [GPU, MEDIA, CORE, WSL]
    catalog = get_builtin_catalog()
    wanted = ["ollama", "open-webui", "vllm", "jellyfin", "radarr", "sonarr", "postgresql", "vaultwarden"]
    allocs = [ServiceAllocation(service_id=s, enabled=True) for s in wanted]
    recs = {r.service_id: r.recommended_node_id for r in auto_optimize_plan(nodes, catalog, allocs)}

    assert set(recs) == set(wanted)
    assert recs["ollama"] == "gpu"
    assert recs["vllm"] == "gpu"
    assert recs["jellyfin"] == "media"  # Intel QuickSync
    assert recs["radarr"] == recs["jellyfin"]  # shares /media volumes
    assert recs["sonarr"] == recs["jellyfin"]
    assert recs["postgresql"] != "wsl"
    assert recs["vaultwarden"] != "wsl"


def test_planner_skips_gpu_only_service_without_gpu():
    allocs = [ServiceAllocation(service_id="vllm", enabled=True)]
    assert auto_optimize_plan([CORE, WSL], get_builtin_catalog(), allocs) == []


def _recs(nodes, wanted, ctx, placements=None):
    allocs = [ServiceAllocation(service_id=s, node_id=(placements or {}).get(s), enabled=True) for s in wanted]
    return {r.service_id: r for r in auto_optimize_plan(nodes, get_builtin_catalog(), allocs, ctx)}


def test_planner_keeps_running_service_in_place():
    # Hardware alone would put ollama on the GPU box, but it already runs on core.
    ctx = PlacementContext(nodes={"core": NodeObservation(containers=[
        ObservedContainer(name="ollama", image="ollama/ollama:latest", ports={(11434, "tcp")},
                          compose_project="homelab", mem_mb=6100.0, cpu_percent=12.0)])})
    recs = _recs([GPU, MEDIA, CORE], ["ollama", "open-webui"], ctx, {"ollama": "gpu"})
    assert recs["ollama"].recommended_node_id == "core"
    assert recs["ollama"].action == "keep"
    assert recs["ollama"].current_node_id == "gpu"
    assert "6100 MB" in recs["ollama"].reason
    assert recs["ollama"].warnings == []
    # open-webui depends on ollama, so it goes next to the running copy.
    assert recs["open-webui"].recommended_node_id == "core"
    assert any("already running" in f.text for f in recs["open-webui"].factors)


def test_planner_flags_copies_outside_homeorch():
    ctx = PlacementContext(nodes={
        "core": NodeObservation(containers=[ObservedContainer(name="vw", image="vaultwarden/server:1.32")]),
        "media": NodeObservation(containers=[ObservedContainer(name="vaultwarden", image="vaultwarden/server",
                                                               compose_project="vaultwarden")]),
    })
    rec = _recs([MEDIA, CORE], ["vaultwarden"], ctx)["vaultwarden"]
    assert rec.action == "keep"
    assert len(rec.warnings) == 2  # outside HomeOrch, and a second copy
    assert any("second copy" in w for w in rec.warnings)


def test_planner_avoids_ports_held_by_other_containers():
    ctx = PlacementContext(nodes={"media": NodeObservation(containers=[
        ObservedContainer(name="emby", image="emby/embyserver", ports={(8096, "tcp")})])})
    two_intel = [MEDIA, _node("media2", hostname="10.0.0.30", has_gpu=True, gpu_vendor="intel", gpu_count=1)]
    rec = _recs(two_intel, ["jellyfin"], ctx)["jellyfin"]
    assert rec.recommended_node_id == "media2"
    alt = rec.alternatives[0]
    assert alt.node_id == "media" and "port 8096 already used by 'emby'" in alt.summary


def test_planner_uses_measured_memory_cpu_and_disk():
    a = _node("a", hostname="10.0.0.40", ram_gb=32)
    b = _node("b", hostname="10.0.0.41", ram_gb=32)
    busy = NodeObservation(source="metrics", mem_used_mb=29000, mem_total_mb=32768, cpu_avg=85, cpu_peak=100,
                           disk_used_gb=95, disk_total_gb=100)
    idle = NodeObservation(source="metrics", mem_used_mb=4000, mem_total_mb=32768, cpu_avg=5, cpu_peak=20,
                           disk_used_gb=100, disk_total_gb=500)
    res = optimize_placement([a, b], get_builtin_catalog(),
                             [ServiceAllocation(service_id="postgresql", enabled=True)],
                             PlacementContext(nodes={"a": busy, "b": idle}))
    rec = res.recommendations[0]
    assert rec.recommended_node_id == "b"
    lost = rec.alternatives[0]
    assert lost.node_id == "a" and "RAM" in lost.summary
    summary = {n.node_id: n for n in res.nodes}
    assert summary["a"].disk_free_gb == 5 and summary["b"].source == "metrics"


def test_planner_sizes_from_past_usage_and_skips_offline_nodes():
    a = _node("a", hostname="10.0.0.40", ram_gb=16)
    b = _node("b", hostname="10.0.0.41", ram_gb=16)
    ctx = PlacementContext(nodes={"a": NodeObservation(reachable=False), "b": NodeObservation(reachable=True)},
                           service_memory={"postgresql": 3000.0})
    rec = _recs([a, b], ["postgresql"], ctx)["postgresql"]
    assert rec.recommended_node_id == "b"
    assert any("3000 MB" in f.text for f in rec.factors)
    assert "unreachable" in rec.alternatives[0].summary


def test_planner_ignores_plain_windows_nodes():
    win = _node("win", hostname="10.0.0.50", os_type="windows", ram_gb=128)
    recs = _recs([win, CORE], ["vaultwarden"], PlacementContext())
    assert recs["vaultwarden"].recommended_node_id == "core"


def test_parse_docker_ports_and_matching():
    ports = parse_docker_ports("0.0.0.0:8096->8096/tcp, [::]:8096->8096/tcp, 7359/udp, 0.0.0.0:6000-6002->6000-6002/udp")
    assert ports == {(8096, "tcp"), (6000, "udp"), (6001, "udp"), (6002, "udp")}
    catalog = catalog_map(get_builtin_catalog())
    assert match_service(ObservedContainer(name="x", image="docker.io/jellyfin/jellyfin:10.9"), catalog) == "jellyfin"
    assert match_service(ObservedContainer(name="ollama"), catalog) == "ollama"
    # A database inside another app's stack is that app's, not the catalog service.
    assert match_service(ObservedContainer(name="immich-db", image="pgvector/pgvector:pg16",
                                           compose_service="db"), catalog) is None
    assert match_service(ObservedContainer(name="portainer", image="portainer/portainer-ce:2.21",
                                           compose_service="portainer"), catalog) == "portainer-server"


def test_validation_flags_gpu_and_dependencies():
    catalog = catalog_map(get_builtin_catalog())
    allocs = [
        ServiceAllocation(service_id="vllm", node_id="core", enabled=True),
        ServiceAllocation(service_id="open-webui", node_id="core", enabled=True),
        ServiceAllocation(service_id="mlflow", node_id=None, enabled=True),
    ]
    val = validate_plan([GPU, CORE], allocs, catalog)
    assert not val.is_valid
    assert any("vLLM" in e and "GPU" in e for e in val.errors)
    assert any("depends on 'Ollama'" in w for w in val.warnings)
    assert any("not assigned to a node" in w for w in val.warnings)


def test_validation_port_conflict():
    catalog = catalog_map(get_builtin_catalog())
    allocs = [
        ServiceAllocation(service_id="ollama", node_id="gpu", enabled=True),
        ServiceAllocation(service_id="vllm", node_id="gpu", enabled=True, port_overrides={8000: 11434}),
    ]
    val = validate_plan([GPU], allocs, catalog)
    assert val.port_conflicts and val.port_conflicts[0]["port"] == 11434


def test_parse_discovery_intel_igpu():
    facts = parse_discovery("\n".join([
        "OS=Debian GNU/Linux 12", "CPU=4", "MEM_KB=16000000", "DISK_KB=500000000", "DRI=1",
        "PCI=00:02.0 VGA compatible controller: Intel Corporation AlderLake-S GT1 (rev 0c)",
    ]))
    assert facts.gpu_vendor == "intel"
    assert facts.cpu_cores == 4
    assert facts.ram_gb == 15.3


def test_parse_discovery_multi_nvidia_prefers_docker_info():
    facts = parse_discovery("\n".join([
        "CPU=2", "MEM_KB=2000000", "DOCKER_INFO=32 135000000000",
        "NVIDIA=NVIDIA RTX A6000, 49140", "NVIDIA=NVIDIA RTX A6000, 49140",
    ]), prefer_docker_info=True)
    assert facts.cpu_cores == 32
    assert facts.ram_gb == 125.7
    assert facts.gpu_count == 2 and facts.gpu_info.endswith("x2")


def test_parse_discovery_no_gpu():
    assert parse_discovery("CPU=4\nMEM_KB=1000").gpu_vendor == "none"


def test_parse_metrics_with_gpu():
    sep = "@@HOMEORCH@@"
    output = sep.join([
        "0.50 0.40 0.30 1/200 1234\n",
        "MemTotal:       32000000 kB\nMemAvailable:   16000000 kB\n",
        "1000000000 250000000\n",
        "3600.5 7000.0\n",
        "12\n",
        "7\n",
        "0, NVIDIA GeForce RTX 4070, 87, 9000, 12282, 66, 180.5\n",
    ])
    m = parse_metrics("gpu", output)
    assert m.load_1 == 0.5 and m.cpu_cores == 12 and m.containers_running == 7
    assert m.mem_used_mb == 15625.0
    assert m.gpus[0].utilization_percent == 87 and m.gpus[0].memory_total_mb == 12282


@pytest.mark.parametrize("ref", ["abc;rm -rf /", "$(id)", "../x", "-rf", ""])
def test_container_ref_validation_rejects_injection(ref):
    with pytest.raises(DockerError):
        validate_container_ref(ref)


def test_job_command_is_quoted():
    job = Job(
        id="j1", container_name="homeorch-job-j1", created_at="now", name="t", node_id="gpu",
        image="pytorch/pytorch:latest", command=["python", "-c", "print('hi'); import os"],
        env={"NOTE": "a b $HOME"}, gpus="device=0,1", shm_size="16g", ipc_host=True,
        volumes=[VolumeMapping(host_path="/data/sets", container_path="/data", mode="ro")],
    )
    cmd = build_run_command(job, GPU)
    assert "--gpus '\"device=0,1\"'" in cmd
    assert "'NOTE=a b $HOME'" in cmd
    assert "'print('\"'\"'hi'\"'\"'); import os'" in cmd
    assert "/data/sets:/data:ro" in cmd


def test_job_rejects_bad_env_key():
    job = Job(id="j", container_name="c", created_at="now", name="t", node_id="gpu", image="x",
              env={"BAD KEY": "1"})
    with pytest.raises(DockerError):
        build_run_command(job, GPU)


@pytest.mark.anyio
async def test_iterate_blocking_stops_producer_on_cancel():
    from app.services.streaming import iterate_blocking

    stopped = threading.Event()

    def producer(stop):
        try:
            i = 0
            while not stop.is_set():
                yield f"{i}\n"
                i += 1
                time.sleep(0.01)
        finally:
            stopped.set()

    gen = iterate_blocking(producer)
    first = await gen.__anext__()
    assert first == "0\n"
    await gen.aclose()
    assert stopped.wait(2)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_buildable_service_renders_compose_build_with_escaped_dollars():
    ctx = _ctx({"f1-race-replay": "core"})
    compose, _, warnings = generate_node_compose(CORE, ctx)
    svc = _services(compose)["f1-race-replay"]
    assert svc["image"].startswith("homeorch/f1-race-replay:")
    assert svc["build"]["context"].startswith("https://github.com/IAmTomShaw/f1-race-replay.git#")
    # Compose would otherwise interpolate the start script's shell variables.
    assert '"$$DISPLAY"' in svc["build"]["dockerfile_inline"]
    assert "$DISPLAY" not in svc["build"]["dockerfile_inline"].replace("$$", "")
    assert svc["ports"] == ["6080:6080"]
    assert warnings == []


def test_build_kept_with_gpu_passthrough_unless_gpu_image_is_used():
    ctx = _ctx({"f1-race-replay": "gpu"})
    svc_t = ctx.catalog["f1-race-replay"]
    svc_t.requires_gpu, svc_t.preferred_gpu_type = True, "any"
    assert "build" in _services(generate_node_compose(GPU, ctx)[0])["f1-race-replay"]
    svc_t.gpu_images = {"nvidia": "example/f1:cuda"}
    svc = _services(generate_node_compose(GPU, ctx)[0])["f1-race-replay"]
    assert svc["image"] == "example/f1:cuda" and "build" not in svc
