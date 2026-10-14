import sys
from pathlib import Path

# Add backend directory to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient
from app.main import app

def test_health():
    with TestClient(app) as client:
        res = client.get("/api/health")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "healthy"

def test_nodes_endpoint():
    with TestClient(app) as client:
        res = client.get("/api/nodes")
        assert res.status_code == 200
        nodes = res.json()
        assert len(nodes) >= 4
        os_types = {n["os_type"] for n in nodes}
        assert "ubuntu" in os_types
        assert "pop_os" in os_types
        assert "windows_wsl" in os_types

def test_services_catalog():
    with TestClient(app) as client:
        res = client.get("/api/services")
        assert res.status_code == 200
        catalog = res.json()
        svc_ids = {s["id"] for s in catalog}
        # Check all user requested services
        assert "jellyfin" in svc_ids
        assert "radarr" in svc_ids
        assert "sonarr" in svc_ids
        assert "jellyseerr" in svc_ids
        assert "searxng" in svc_ids
        assert "lightrag" in svc_ids
        assert "postgresql" in svc_ids
        assert "portainer-server" in svc_ids
        assert "portainer-agent" in svc_ids

def test_planner_validation():
    with TestClient(app) as client:
        res = client.get("/api/planner/validate")
        assert res.status_code == 200
        val = res.json()
        assert "is_valid" in val
        assert "node_usage" in val
        assert len(val["node_usage"]) >= 4

def test_deploy_preview():
    with TestClient(app) as client:
        res = client.get("/api/deploy/preview/node-ubuntu-1")
        assert res.status_code == 200
        data = res.json()
        assert "compose_yaml" in data
        assert "services:" in data["compose_yaml"]
        assert "jellyfin" in data["compose_yaml"]
        assert ".env" in data["env_content"] or "PUID" in data["env_content"]

def test_export_all_zip():
    with TestClient(app) as client:
        res = client.get("/api/deploy/export-all")
        assert res.status_code == 200
        assert res.headers["content-type"] == "application/zip"
        assert len(res.content) > 500

def test_frontend_serving():
    with TestClient(app) as client:
        res = client.get("/")
        assert res.status_code == 200
        assert "<!doctype html>" in res.text.lower() or "<html" in res.text.lower()
        assert "HomeOrch" in res.text or "vite" in res.text.lower()

if __name__ == "__main__":
    print("Running HomeOrch API & Frontend Integration Tests...")
    test_health()
    print("[OK] Health check passed")
    test_nodes_endpoint()
    print("[OK] 4-node fleet discovery passed (Ubuntu, Pop!_OS, WSL)")
    test_services_catalog()
    print("[OK] Service catalog passed (Jellyfin, *arr, LightRAG, SearXNG, Postgres, Portainer)")
    test_planner_validation()
    print("[OK] Planner validation passed")
    test_deploy_preview()
    print("[OK] Docker compose generator preview passed")
    test_export_all_zip()
    print("[OK] Full stack zip export passed")
    test_frontend_serving()
    print("[OK] Static frontend serving passed")
    print("\n=== ALL TESTS PASSED SUCCESSFULLY ===")
