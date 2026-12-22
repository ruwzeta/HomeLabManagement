import base64
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.models import DatasetInspection, LayerSpec, MLDataset, MLPlan, MLRun, Node, TrainParams
from app.services import ml as ml_service
from app.services.executor import CommandResult
from app.services.ml_planner import check_plan, parse_ultralytics_model, propagate_shapes

GPU = Node(id="gpu", name="gpu box", hostname="10.0.0.5", gpu_vendor="nvidia", gpu_count=2, gpu_vram_gb=12,
           gpu_info="RTX 3060", has_gpu=True, status="online", deploy_dir="/opt/homelab")
CPU = Node(id="cpu", name="nas", hostname="10.0.0.6", cpu_cores=8, status="online", deploy_dir="/srv/homelab")

YOLO_LISTING = """__YAML__
path: /mnt/data/birds
train: images/train
val: images/val
names:
  0: sparrow
  1: crow
__COUNTS__
    120 ./images/train
     30 ./images/val
__LABELS__
150
"""


def _plan(**kw) -> MLPlan:
    return MLPlan(id="p1", created_at="now", updated_at="now", name="birds", **kw)


def _dataset(node="gpu", **kw) -> MLDataset:
    return MLDataset(id="d1", created_at="now", name="birds", node_id=node, path="/mnt/data/birds", **kw)


def _run(**kw) -> MLRun:
    base = dict(id="r1", job_id="r1", created_at="now", name="t", framework="ultralytics", task="detect",
                node_id="gpu", output_dir="", plan_id="p1", kind="train")
    return MLRun(**{**base, **kw})


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------

def test_layer_shapes_and_params():
    layers = [
        LayerSpec(type="conv2d", out_channels=16, kernel_size=3, padding=1),
        LayerSpec(type="relu"),
        LayerSpec(type="maxpool2d", kernel_size=2, stride=2),
        LayerSpec(type="flatten"),
        LayerSpec(type="linear", out_features=10),
    ]
    shapes, errors = propagate_shapes(layers, [3, 32, 32])
    assert errors == []
    assert [s.output_shape for s in shapes] == [[16, 32, 32], [16, 32, 32], [16, 16, 16], [4096], [10]]
    assert shapes[0].params == 3 * 16 * 9 + 16
    assert shapes[-1].params == 4096 * 10 + 10


def test_linear_without_flatten_is_caught():
    _, errors = propagate_shapes([LayerSpec(type="conv2d", out_channels=4), LayerSpec(type="linear", out_features=2)],
                                 [1, 28, 28])
    assert "add a flatten layer" in errors[0]


def test_shrinking_network_is_caught():
    _, errors = propagate_shapes([LayerSpec(type="maxpool2d", kernel_size=2, stride=2)] * 6, [3, 16, 16])
    assert "shrinks" in errors[0]


def test_classifier_must_match_dataset_classes_and_warns_on_softmax():
    dataset = _dataset(format="imagefolder", inspection=DatasetInspection(ok=True, checked_at="now", classes=["a", "b", "c"]))
    plan = _plan(framework="pytorch", task="classify", input_shape=[3, 8, 8], dataset_id="d1", layers=[
        LayerSpec(type="flatten"), LayerSpec(type="linear", out_features=2), LayerSpec(type="softmax")])
    check = check_plan(plan, dataset, [GPU])
    assert not check.ok
    assert any("3 classes" in e for e in check.errors)
    assert any("softmax" in w for w in check.warnings)
    assert check.params == 8 * 8 * 3 * 2 + 2


def test_ultralytics_plan_check_recommends_dataset_node():
    dataset = _dataset(node="cpu", inspection=DatasetInspection(ok=True, checked_at="now", classes=["a"],
                                                                 splits={"train": 10, "val": 2}))
    check = check_plan(_plan(base_model="yolo26s.pt", dataset_id="d1"), dataset, [GPU, CPU])
    assert check.ok
    assert check.params == 9_500_000
    assert check.est_train_vram_gb and check.est_train_vram_gb > 1
    # The GPU box scores higher but the data is on the NAS, so that's where it has to run.
    assert check.recommended_node_id == "cpu"
    assert "another node" in next(f for f in check.node_fits if f.node_id == "gpu").reason


def test_ultralytics_model_name_must_match_task():
    assert parse_ultralytics_model("yolo26m-seg.pt") == {"family": "yolo26", "size": "m", "task": "segment", "pretrained": True}
    check = check_plan(_plan(base_model="yolo26n.pt", task="segment"), None, [GPU])
    assert any("yolo26n-seg.pt" in e for e in check.errors)


def test_plan_rejects_unknown_training_argument_names(client):
    res = client.post("/api/ml/plans/check", json={"name": "x", "params": {"extra": {"rm -rf": 1}}})
    assert res.status_code == 422


# ---------------------------------------------------------------------------
# Building runs
# ---------------------------------------------------------------------------

def test_train_run_on_gpu_node_uses_cuda_image_and_mounts():
    job, cfg = ml_service.build_run(_run(), _plan(dataset_id="d1"), _dataset(format="yolo"), GPU, None)
    assert job.image == ml_service.GPU_IMAGE
    assert job.gpus == "all" and cfg["device"] == "0"
    mounts = {(v.host_path, v.container_path, v.mode) for v in job.volumes}
    assert ("/opt/homelab/ml", "/ml", "rw") in mounts
    assert ("/mnt/data/birds", "/data", "ro") in mounts
    assert cfg["model"] == "yolo26n.pt"
    assert cfg["dataset_host_path"] == "/mnt/data/birds"
    assert job.command == ["python", "/ml/runs/r1/runner.py", "/ml/runs/r1/config.json"]


def test_explicit_gpus_are_renumbered_inside_the_container():
    job, cfg = ml_service.build_run(_run(device="1"), _plan(dataset_id="d1"), _dataset(format="yolo"), GPU, None)
    assert job.gpus == "device=1" and cfg["device"] == "0"
    job, cfg = ml_service.build_run(_run(device="all"), _plan(dataset_id="d1"), _dataset(format="yolo"), GPU, None)
    assert cfg["device"] == "0,1" and job.ipc_host
    with pytest.raises(ml_service.MLError):
        ml_service.build_run(_run(device="3"), _plan(), _dataset(format="yolo"), GPU, None)


def test_cpu_node_falls_back_to_cpu_image():
    job, cfg = ml_service.build_run(_run(node_id="cpu"), _plan(), _dataset(node="cpu", format="yolo"), CPU, None)
    assert job.image == ml_service.CPU_IMAGE and job.gpus is None and cfg["device"] == "cpu"


def test_run_must_be_where_the_data_is():
    with pytest.raises(ml_service.MLError, match="another node"):
        ml_service.build_run(_run(), _plan(), _dataset(node="cpu", format="yolo"), GPU, None)


def test_predict_with_sahi_mounts_source_and_uses_trained_weights():
    trained = _run(id="aaaaaa1111", status="succeeded")
    run = _run(kind="predict", source="/mnt/cams/frame.jpg", weights="run:aaaaaa1111", sahi={"enabled": True})
    job, cfg = ml_service.build_run(run, _plan(), None, GPU, trained)
    assert ("/mnt/cams/frame.jpg", "/source/frame.jpg", "ro") in {(v.host_path, v.container_path, v.mode) for v in job.volumes}
    assert cfg["source"] == "/source/frame.jpg"
    assert cfg["model"] == "/ml/runs/aaaaaa1111/weights/best.pt"
    assert cfg["sahi"]["enabled"] and cfg["sahi"]["slice_width"] == 640


def test_custom_network_needs_trained_weights_to_evaluate():
    plan = _plan(framework="pytorch", task="classify", input_shape=[4], layers=[LayerSpec(type="linear", out_features=2)])
    with pytest.raises(ml_service.MLError, match="needs weights"):
        ml_service.build_run(_run(kind="val", framework="pytorch", task="classify"), plan,
                             _dataset(format="csv", target_column="y"), GPU, None)


def test_sahi_needs_an_ultralytics_detector():
    plan = _plan(framework="pytorch", task="classify", input_shape=[4], layers=[LayerSpec(type="linear", out_features=2)])
    with pytest.raises(ml_service.MLError, match="SAHI"):
        ml_service.build_run(_run(kind="predict", source="/x/a.jpg", weights="/opt/homelab/ml/w.pt",
                                  sahi={"enabled": True}), plan, None, GPU, None)


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

def test_dataset_inspect_plan_and_run_lifecycle(demo_client, fake_executor, run_gpu_queue):
    state = {"Status": "running", "ExitCode": 0, "StartedAt": "2026-10-21T10:00:00Z", "FinishedAt": ""}
    reports = {"progress": "", "result": ""}
    png = b"\x89PNG\r\n\x1a\nfake"
    fake = fake_executor([
        (r"__YAML__", CommandResult(0, YOLO_LISTING, "")),
        (r"^docker run -d", CommandResult(0, "f00dfeedbeef\n", "")),
        (r"^docker inspect", lambda cmd: CommandResult(0, json.dumps(state), "")),
        (r"progress\.json", lambda cmd: CommandResult(0, f"{reports['progress']}\n\x1e\n{reports['result']}", "")),
        (r"^find .* -printf", CommandResult(0, "weights/best.pt\t5544453\ntrain/results.png\t120000\n", "")),
        (r"base64 <", CommandResult(0, f"{len(png)}\n{base64.b64encode(png).decode()}\n", "")),
    ])

    ds = demo_client.post("/api/ml/datasets", json={"name": "birds", "node_id": "node-popos", "path": "/mnt/data/birds"}).json()
    ds = demo_client.post(f"/api/ml/datasets/{ds['id']}/inspect").json()
    assert ds["inspection"]["ok"], ds["inspection"]
    assert ds["inspection"]["classes"] == ["sparrow", "crow"]
    assert ds["inspection"]["splits"] == {"train": 120, "val": 30}

    plan = demo_client.post("/api/ml/plans", json={
        "name": "birds yolo26", "base_model": "yolo26s.pt", "dataset_id": ds["id"], "params": {"epochs": 3},
    }).json()
    check = demo_client.post(f"/api/ml/plans/{plan['id']}/check").json()
    assert check["ok"] and check["recommended_node_id"] == "node-popos"

    run = demo_client.post("/api/ml/runs", json={"plan_id": plan["id"], "kind": "train"}).json()
    assert run["status"] == "queued" and run["when"] == "overnight", run
    run_gpu_queue("23:30")
    assert run["node_id"] == "node-popos" and run["device_used"] == "cuda:0"
    assert run["output_dir"] == f"/home/homelab/homelab/ml/runs/{run['id']}"
    docker_run = next(c for c in fake.commands if c.startswith("docker run -d"))
    assert "--gpus all" in docker_run and "ultralytics/ultralytics:latest " in docker_run
    assert "/mnt/data/birds:/data:ro" in docker_run
    cfg = json.loads(fake.files[f"{run['output_dir']}/config.json"])
    assert cfg["params"]["epochs"] == 3 and cfg["model"] == "yolo26s.pt"
    assert "def main(config_path)" in fake.files[f"{run['output_dir']}/runner.py"]
    # The run is also visible as a plain job in the AI Lab.
    assert any(j["id"] == run["job_id"] for j in demo_client.get("/api/jobs?refresh=false").json())

    reports["progress"] = json.dumps({"epoch": 2, "epochs": 3, "metrics": {"metrics/mAP50-95(B)": 0.4},
                                      "history": [{"epoch": 1, "metrics/mAP50-95(B)": 0.3},
                                                  {"epoch": 2, "metrics/mAP50-95(B)": 0.4}]})
    running = demo_client.get(f"/api/ml/runs/{run['id']}").json()
    assert running["status"] == "running" and running["epoch"] == 2 and len(running["history"]) == 2

    state.update(Status="exited", ExitCode=0, FinishedAt="2026-10-21T11:00:00Z")
    reports["result"] = json.dumps({"status": "succeeded", "summary": "Trained 3 epochs: mAP50-95 0.450",
                                    "metrics": {"metrics/mAP50-95(B)": 0.45, "bogus": "x"},
                                    "per_class": [{"class": "crow", "map50_95": 0.5}]})
    done = demo_client.get(f"/api/ml/runs/{run['id']}").json()
    assert done["status"] == "succeeded" and done["result_loaded"]
    assert done["metrics"] == {"metrics/mAP50-95(B)": 0.45}
    assert done["per_class"][0]["class"] == "crow"

    artifacts = demo_client.get(f"/api/ml/runs/{run['id']}/artifacts").json()
    assert [a["path"] for a in artifacts] == ["train/results.png", "weights/best.pt"]
    img = demo_client.get(f"/api/ml/runs/{run['id']}/files/train/results.png")
    assert img.status_code == 200 and img.content == png and img.headers["content-type"] == "image/png"
    assert demo_client.get(f"/api/ml/runs/{run['id']}/files/../../etc/passwd").status_code in (400, 404)
    # Files the container wrote are untrusted: HTML is never rendered, and symlinks can't leave the run folder.
    page = demo_client.get(f"/api/ml/runs/{run['id']}/files/train/report.html")
    assert page.headers["content-type"].startswith("text/plain") and "sandbox" in page.headers["content-security-policy"]
    svg = demo_client.get(f"/api/ml/runs/{run['id']}/files/train/plot.svg")
    assert svg.headers["content-type"] == "application/octet-stream"
    assert svg.headers["content-disposition"].startswith("attachment")
    fake.symlinks[f"{run['output_dir']}/train/key.png"] = "/home/homelab/.ssh/id_rsa"
    assert demo_client.get(f"/api/ml/runs/{run['id']}/files/train/key.png").status_code == 400
    fake.symlinks[run["output_dir"]] = "/home/homelab/.ssh"  # the whole run folder swapped for a link
    assert demo_client.get(f"/api/ml/runs/{run['id']}/files/train/results.png").status_code == 400
    del fake.symlinks[run["output_dir"]]

    # A val run with the trained weights, then clean up with the files.
    val = demo_client.post("/api/ml/runs", json={"plan_id": plan["id"], "kind": "val", "weights": f"run:{run['id']}"}).json()
    assert val["status"] == "queued" and val["when"] == "now"
    val_cfg = json.loads(fake.files[f"{val['output_dir']}/config.json"])
    assert val_cfg["model"] == f"/ml/runs/{run['id']}/weights/best.pt"

    assert demo_client.delete(f"/api/ml/runs/{run['id']}?delete_files=true").status_code == 200
    rm = next(c for c in fake.commands if "--entrypoint rm" in c)
    assert f"-rf /runs/{run['id']}" in rm
    assert [r["id"] for r in demo_client.get("/api/ml/runs?refresh=false").json()] == [val["id"]]


def test_run_that_dies_without_a_result_is_failed(demo_client, fake_executor):
    state = {"Status": "exited", "ExitCode": 137, "StartedAt": "x", "FinishedAt": "y"}
    fake_executor([
        (r"^docker run -d", CommandResult(0, "abc\n", "")),
        (r"^docker inspect", lambda cmd: CommandResult(0, json.dumps(state), "")),
        (r"progress\.json", CommandResult(0, "\n\x1e\n", "")),
    ])
    plan = demo_client.post("/api/ml/plans", json={"name": "p"}).json()
    run = demo_client.post("/api/ml/runs", json={"plan_id": plan["id"], "kind": "predict", "node_id": "node-ubuntu-2",
                                                 "source": "/media/photos"}).json()
    assert run["device_used"] == "cpu"
    failed = demo_client.get(f"/api/ml/runs/{run['id']}").json()
    assert failed["status"] == "failed" and "137" in failed["error"]


def test_stopped_training_is_resumed_in_place(demo_client, fake_executor, run_gpu_queue):
    state = {"Status": "running", "ExitCode": 0, "StartedAt": "x", "FinishedAt": ""}
    reports = {"progress": json.dumps({"epoch": 7, "epochs": 50, "history": [{"epoch": 7}]}), "result": ""}
    saved = {"epoch": False}
    fake = fake_executor([
        (r"^docker run -d", CommandResult(0, "abc\n", "")),
        (r"^docker inspect", lambda cmd: CommandResult(0, json.dumps(state), "")),
        (r"^cat .*progress\.json", lambda cmd: CommandResult(0, f"{reports['progress']}\n\x1e\n{reports['result']}", "")),
        (r"^test -f .*resume\.pt", lambda cmd: CommandResult(0 if saved["epoch"] else 1, "", "")),
    ])
    ds = demo_client.post("/api/ml/datasets", json={"name": "b", "node_id": "node-popos", "path": "/mnt/b"}).json()
    plan = demo_client.post("/api/ml/plans", json={"name": "p", "dataset_id": ds["id"]}).json()
    run = demo_client.post("/api/ml/runs", json={"plan_id": plan["id"], "kind": "train"}).json()
    url = f"/api/ml/runs/{run['id']}"
    run_gpu_queue("23:30")
    config = json.loads(fake.files[f"{run['output_dir']}/config.json"])
    assert config["resume"] is False
    assert demo_client.post(f"{url}/resume").status_code == 409  # still running

    # Stopping keeps the progress made since ML Studio last looked.
    stopped = demo_client.post(f"{url}/cancel").json()
    assert stopped["status"] == "cancelled" and stopped["epoch"] == 7 and stopped["history"] == [{"epoch": 7}]

    res = demo_client.post(f"{url}/resume")
    assert res.status_code == 409 and "no saved epoch" in res.json()["detail"]
    assert demo_client.get(url).json()["status"] == "cancelled"

    # The plan isn't needed: the run goes on with the settings it started with.
    saved["epoch"] = True
    demo_client.delete(f"/api/ml/plans/{plan['id']}")
    fake.commands.clear()
    resumed = demo_client.post(f"{url}/resume").json()
    assert resumed["id"] == run["id"] and resumed["status"] == "queued" and resumed["finished_at"] is None
    run_gpu_queue("23:31")
    assert json.loads(fake.files[f"{run['output_dir']}/config.json"]) == {**config, "resume": True}
    cleared = next(i for i, c in enumerate(fake.commands) if "docker rm -f" in c and "result.json" in c)
    assert cleared < next(i for i, c in enumerate(fake.commands) if c.startswith("docker run -d"))
    reports["progress"] = json.dumps({"epoch": 8, "epochs": 50, "history": [{"epoch": 7}, {"epoch": 8}]})
    assert demo_client.get(url).json()["epoch"] == 8


def test_resuming_twice_at_once_starts_one_container(demo_client, fake_executor, run_gpu_queue):
    def slow_check(_):
        time.sleep(0.3)
        return CommandResult(0, "", "")

    fake = fake_executor([(r"^test -f .*resume\.pt", slow_check)])
    ds = demo_client.post("/api/ml/datasets", json={"name": "b", "node_id": "node-popos", "path": "/mnt/b"}).json()
    plan = demo_client.post("/api/ml/plans", json={"name": "p", "dataset_id": ds["id"]}).json()
    run = demo_client.post("/api/ml/runs", json={"plan_id": plan["id"], "kind": "train"}).json()
    demo_client.post(f"/api/ml/runs/{run['id']}/cancel")
    fake.commands.clear()
    with ThreadPoolExecutor(2) as pool:
        codes = sorted(r.status_code for r in pool.map(lambda _: demo_client.post(f"/api/ml/runs/{run['id']}/resume"), range(2)))
    assert codes == [200, 409]
    run_gpu_queue("23:30")
    run_gpu_queue("23:31")
    assert sum(c.startswith("docker run -d") for c in fake.commands) == 1


def test_run_errors_are_reported(demo_client):
    plan = demo_client.post("/api/ml/plans", json={"name": "p"}).json()
    res = demo_client.post("/api/ml/runs", json={"plan_id": plan["id"], "kind": "train", "node_id": "node-popos"})
    assert res.status_code == 400 and "dataset" in res.json()["detail"]
    res = demo_client.post("/api/ml/runs", json={"plan_id": plan["id"], "kind": "predict", "node_id": "node-popos",
                                                 "source": "/x:/etc"})
    assert res.status_code == 422


# ---------------------------------------------------------------------------
# The runner script (executed on nodes)
# ---------------------------------------------------------------------------

sys.path.insert(0, str(Path(ml_service.__file__).parent))
import homeorch_ml_runner as runner  # noqa: E402


def test_runner_rewrites_dataset_paths_for_the_mount():
    assert runner._swap_prefix("/mnt/data/birds/images/val", "/mnt/data/birds", "/data") == "/data/images/val"
    assert runner._swap_prefix(["/mnt/data/birds/a", "b"], "/mnt/data/birds", "/data") == ["/data/a", "b"]
    assert runner._swap_prefix("/elsewhere/x", "/mnt/data/birds", "/data") == "/elsewhere/x"
    assert str(runner.label_path("/data/images/train/a/b.jpg")) == "/data/labels/train/a/b.txt"


def test_runner_matches_predictions_like_ultralytics():
    np = pytest.importorskip("numpy")
    labels = np.array([[0, 0, 0, 10, 10], [1, 20, 20, 30, 30]], dtype=float)
    preds = np.array([[0, 0, 10, 10], [20, 20, 30, 31], [50, 50, 60, 60]], dtype=float)
    iou = runner.box_iou(labels[:, 1:], preds)
    correct = runner.match_predictions(np.array([0, 1, 0.0]), labels[:, 0], iou, np.linspace(0.5, 0.95, 10))
    assert correct[0].all()  # exact box: correct at every threshold
    assert correct[1, 0] and not correct[1, -1]  # IoU ~0.91
    assert not correct[2].any()


def tabular_config(tmp_path, name="run", **params):
    """A config.json that trains a small classifier; returns its path and the run's folder."""
    data = tmp_path / "data.csv"
    rows = ["a,b,label"] + [f"{i % 7},{(i * 3) % 5},{'big' if i % 7 + (i * 3) % 5 > 5 else 'small'}" for i in range(120)]
    data.write_text("\n".join(rows) + "\n")
    out = tmp_path / name
    cfg = {
        "run_id": "t1", "kind": "train", "framework": "pytorch", "task": "classify", "output_dir": str(out),
        "models_dir": str(tmp_path / "models"), "dataset_format": "csv", "csv_file": str(data), "target_column": "label",
        "device": "cpu", "model": "(new network)", "input_shape": [2], "imgsz": None, "conf": 0.25, "iou": 0.7,
        "sahi": {"enabled": False}, "export_format": "torchscript",
        "layers": [{"type": "linear", "out_features": 16, "kernel_size": 3, "stride": 1, "padding": 0, "output_size": 1, "p": 0.5},
                   {"type": "relu"}, {"type": "linear", "out_features": 2}],
        "params": {**TrainParams(batch=16, lr0=0.05, optimizer="Adam", **params).model_dump()},
    }
    config = tmp_path / f"{name}.json"
    config.write_text(json.dumps(cfg))
    return config, out


def test_runner_trains_a_tabular_network(tmp_path):
    pytest.importorskip("torch")
    config, out = tabular_config(tmp_path, epochs=40)
    assert runner.main(str(config)) == 0
    result = json.loads((out / "result.json").read_text())
    assert result["status"] == "succeeded", result
    assert result["metrics"]["val/accuracy"] > 0.8
    assert (out / "weights" / "best.pt").exists()
    progress = json.loads((out / "progress.json").read_text())
    assert progress["epochs"] == 40 and len(progress["history"]) == progress["epoch"]
    assert not (out / "resume.pt").exists()


def test_resumed_network_ends_up_like_one_that_never_stopped(tmp_path, monkeypatch):
    torch = pytest.importorskip("torch")
    whole, whole_out = tabular_config(tmp_path, "whole", epochs=12, cos_lr=True)
    assert runner.main(str(whole)) == 0
    config, out = tabular_config(tmp_path, "stopped", epochs=12, cos_lr=True)

    keep = runner.keep_for_resume

    def stop_before_saving_epoch_6(folder, write):
        if json.loads((folder / "progress.json").read_text())["epoch"] == 6:
            raise KeyboardInterrupt  # what `docker stop` turns into
        keep(folder, write)

    monkeypatch.setattr(runner, "keep_for_resume", stop_before_saving_epoch_6)
    assert runner.main(str(config)) == 143
    monkeypatch.setattr(runner, "keep_for_resume", keep)
    config.write_text(json.dumps({**json.loads(config.read_text()), "resume": True}))
    assert runner.main(str(config)) == 0

    def history(folder):
        return json.loads((folder / "result.json").read_text())["history"]
    assert [h["epoch"] for h in history(out)] == list(range(1, 13))
    assert history(out) == history(whole_out)
    ours, theirs = (torch.load(o / "weights" / "last.pt", weights_only=True)["state_dict"] for o in (out, whole_out))
    assert all(torch.equal(ours[k], theirs[k]) for k in theirs)


def test_yolo_epoch_is_reported_before_it_can_be_resumed_from(tmp_path, monkeypatch):
    out = tmp_path / "run"
    last = tmp_path / "last.pt"

    class Trainer:
        epoch, epochs, tloss, metrics = 0, 5, None, {}
        optimizer = type("Optimizer", (), {"param_groups": []})

        def label_loss_items(self, loss, prefix):
            return {f"{prefix}/box_loss": 1.0}

    class YOLO:
        def __init__(self, *args, **kwargs):
            self.hooks = {}

        def add_callback(self, name, hook):
            self.hooks[name] = hook

        def train(self, **kwargs):
            trainer = Trainer()
            trainer.last = last
            for trainer.epoch in range(2):
                last.write_text(f"epoch {trainer.epoch + 1}")
                self.hooks["on_model_save"](trainer)
                if trainer.epoch == 1:
                    raise KeyboardInterrupt  # stopped between saving and reporting the second epoch
                self.hooks["on_fit_epoch_end"](trainer)

    monkeypatch.setitem(sys.modules, "ultralytics", type("ultralytics", (), {"YOLO": YOLO}))
    monkeypatch.chdir(tmp_path)
    cfg = {"run_id": "y", "kind": "train", "framework": "ultralytics", "task": "classify", "output_dir": str(out),
           "models_dir": str(tmp_path / "models"), "device": "cpu", "model": "m.pt", "params": {"imgsz": 64}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    assert runner.main(str(tmp_path / "config.json")) == 143
    assert (out / "resume.pt").read_text() == "epoch 1"
    assert json.loads((out / "progress.json").read_text())["epoch"] == 1


def test_resume_without_a_saved_epoch_explains_itself(tmp_path):
    pytest.importorskip("torch")
    config, out = tabular_config(tmp_path, epochs=3)
    config.write_text(json.dumps({**json.loads(config.read_text()), "resume": True}))
    assert runner.main(str(config)) == 1
    assert "no saved epoch" in json.loads((out / "result.json").read_text())["error"]


def test_runner_reports_failures(tmp_path):
    cfg = {"run_id": "t2", "kind": "train", "framework": "pytorch", "task": "classify", "output_dir": str(tmp_path / "o"),
           "models_dir": str(tmp_path / "m"), "device": "cpu", "model": "x", "params": {}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    assert runner.main(str(tmp_path / "config.json")) == 1
    result = json.loads((tmp_path / "o" / "result.json").read_text())
    assert result["status"] == "failed" and result["error"]
