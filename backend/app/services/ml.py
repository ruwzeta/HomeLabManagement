"""
ML Studio runs on nodes.

A run (train / val / test / predict / export) is a HomeOrch job: a detached
container started from the Ultralytics image (CUDA on NVIDIA nodes, CPU image
elsewhere) that executes ``homeorch_ml_runner.py`` with a JSON config. Everything
a run produces stays on the node under ``<deploy_dir>/ml``:

    ml/models/        base weights downloaded by Ultralytics (shared cache)
    ml/runs/<id>/     config.json, runner.py, progress.json, result.json,
                      weights/best.pt, plots, predictions

The dataset is mounted read-only at /data, a prediction source at /source.
"""
import csv
import json
import posixpath
import re
import shlex
from collections import Counter
from pathlib import Path
from typing import Optional

import yaml

from app.models import (
    DatasetInspection, Job, MLArtifact, MLDataset, MLPlan, MLRun, Node, VolumeMapping,
)
from app.services import executor as ex
from app.services import jobs as job_service
from app.services.docker_ops import DockerError

RUNNER_SCRIPT = Path(__file__).with_name("homeorch_ml_runner.py").read_text()
GPU_IMAGE = "ultralytics/ultralytics:latest"
CPU_IMAGE = "ultralytics/ultralytics:latest-cpu"
IMAGE_FIND = r"\( -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.png' -o -iname '*.bmp' -o -iname '*.webp' -o -iname '*.tif' -o -iname '*.tiff' \)"
MAX_DOWNLOAD_BYTES = 512 * 2**20
SAFE_REL_PATH = re.compile(r"^[^/\x00\n][^\x00\n]*$")


class MLError(Exception):
    pass


def host_path(node: Node, path: str) -> str:
    return job_service._host_path(node, path).rstrip("/") or "/"


def ml_root(node: Node) -> str:
    return f"{node.deploy_dir.rstrip('/')}/ml"


def run_dir(node: Node, run_id: str) -> str:
    return f"{ml_root(node)}/runs/{run_id}"


def resolve_device(node: Node, requested: str, framework: str) -> tuple[Optional[str], str]:
    """(docker --gpus value, device string inside the container)."""
    cuda = node.gpu_vendor == "nvidia" and node.gpu_count > 0
    if requested == "cpu" or not cuda:
        return None, "cpu"
    if requested == "auto":
        return "all", "0"
    if requested == "all":
        count = 1 if framework == "pytorch" else max(node.gpu_count, 1)
        return "all", ",".join(str(i) for i in range(count))
    indices = requested.split(",")
    if any(int(i) >= max(node.gpu_count, 1) for i in indices):
        raise MLError(f"{node.name} has {node.gpu_count} GPU(s); GPU {requested} doesn't exist.")
    # --gpus device=1,2 renumbers them inside the container as 0,1.
    return f"device={requested}", ",".join(str(i) for i in range(len(indices)))


def build_run(run: MLRun, plan: MLPlan, dataset: Optional[MLDataset], node: Node,
              weights_run: Optional[MLRun]) -> tuple[Job, dict]:
    """The job (container) and runner config for a run. Raises MLError for runs that can't work."""
    kind = run.kind
    root = ml_root(node)
    rdir = run_dir(node, run.id)
    volumes = [VolumeMapping(host_path=root, container_path="/ml")]
    params = {**plan.params.model_dump(), **run.params}

    cfg: dict = {
        "run_id": run.id, "kind": kind, "framework": plan.framework, "task": plan.task,
        "output_dir": f"/ml/runs/{run.id}", "models_dir": "/ml/models",
        "params": params, "imgsz": run.imgsz, "conf": run.conf, "iou": run.iou,
        "sahi": run.sahi.model_dump(), "export_format": run.export_format,
        "layers": [layer.model_dump() for layer in plan.layers], "input_shape": plan.input_shape,
    }

    if kind in ("train", "val", "test"):
        if not dataset:
            raise MLError(f"A {kind} run needs a dataset; pick one in the plan or the run.")
    if dataset:
        if dataset.node_id != node.id:
            raise MLError(f"Dataset {dataset.name} is on another node; run on that node or copy the data.")
        data_path = host_path(node, dataset.path)
        cfg["dataset_format"] = dataset.format
        cfg["dataset_host_path"] = data_path
        cfg["data_yaml"] = dataset.data_yaml
        cfg["target_column"] = dataset.target_column
        if dataset.format == "csv":
            volumes.append(VolumeMapping(host_path=data_path, container_path="/data/data.csv", mode="ro"))
            cfg["csv_file"] = "/data/data.csv"
        else:
            volumes.append(VolumeMapping(host_path=data_path, container_path="/data", mode="ro"))

    if kind == "predict":
        if not run.source:
            raise MLError("A predict run needs a source: an image, folder or video on the node.")
        src = host_path(node, run.source)
        name = posixpath.basename(src)
        is_file = bool(posixpath.splitext(name)[1])
        target = f"/source/{name}" if is_file else "/source"
        volumes.append(VolumeMapping(host_path=src, container_path=target, mode="ro"))
        cfg["source"] = target
        if run.sahi.enabled and plan.framework != "ultralytics":
            raise MLError("SAHI sliced inference works with Ultralytics detection models.")
    if run.sahi.enabled and kind in ("val", "test") and plan.task != "detect":
        raise MLError("SAHI validation is for detection models; turn SAHI off for this task.")

    # Weights: an earlier train run, a file on the node, or the plan's base model.
    if run.weights and run.weights.startswith("run:"):
        if not weights_run:
            raise MLError("The run whose weights you picked no longer exists.")
        if weights_run.node_id != node.id:
            raise MLError("Those weights are on another node; run on the node that trained them.")
        if weights_run.kind != "train" or weights_run.status != "succeeded":
            raise MLError("Pick weights from a train run that succeeded.")
        cfg["model"] = f"/ml/runs/{weights_run.id}/weights/best.pt"
        cfg["model_is_checkpoint"] = True
    elif run.weights:
        path = host_path(node, run.weights)
        if path.startswith(root + "/"):
            cfg["model"] = "/ml/" + path[len(root) + 1:]
        else:
            cfg["model"] = f"/weights/{posixpath.basename(path)}"
            volumes.append(VolumeMapping(host_path=path, container_path=cfg["model"], mode="ro"))
        cfg["model_is_checkpoint"] = True
    elif plan.framework == "ultralytics":
        cfg["model"] = plan.base_model
    elif kind == "train":
        cfg["model"] = "(new network)"
    else:
        raise MLError(f"A {kind} run of a custom network needs weights from a train run.")

    gpus, device = resolve_device(node, run.device, plan.framework)
    cfg["device"] = device
    image = run.image or (GPU_IMAGE if gpus else CPU_IMAGE)
    job = Job(
        id=run.job_id,
        container_name=job_service.container_name_for(run.job_id),
        created_at=run.created_at,
        name=run.name,
        node_id=node.id,
        when=run.when or "now",
        image=image,
        command=["python", f"/ml/runs/{run.id}/runner.py", f"/ml/runs/{run.id}/config.json"],
        env={"PYTHONUNBUFFERED": "1", "YOLO_CONFIG_DIR": "/ml/.ultralytics"},
        volumes=volumes,
        gpus=gpus,
        shm_size="8g" if gpus else "2g",
        ipc_host="," in device,
        workdir="/ml/models",
    )
    run.output_dir = rdir
    run.device_used = "cpu" if device == "cpu" else f"cuda:{device}"
    return job, cfg


def write_files(node: Node, run: MLRun, cfg: dict) -> None:
    """The run's folder with everything its container needs to start, now or later from the queue."""
    rdir = run.output_dir  # a resumed run stays where it started, even if the node's deploy dir changed
    root = posixpath.dirname(posixpath.dirname(rdir))
    with ex.get_executor(node) as executor:
        result = executor.run(f"mkdir -p {shlex.quote(rdir)} {shlex.quote(root + '/models')} "
                              f"{shlex.quote(root + '/.ultralytics')}")
        if not result.ok:
            raise MLError(f"Can't create {rdir} on {node.name}: {(result.stderr or result.stdout).strip()}")
        executor.write_file(f"{rdir}/runner.py", RUNNER_SCRIPT)
        executor.write_file(f"{rdir}/config.json", json.dumps(cfg, indent=1))


def launch(node: Node, job: Job, run: MLRun, cfg: dict) -> None:
    write_files(node, run, cfg)
    job_service.launch_job(node, job)


def has_saved_epoch(node: Node, run: MLRun) -> bool:
    rdir = shlex.quote(run.output_dir)
    with ex.get_executor(node) as executor:
        return executor.run(f"test -f {rdir}/resume.pt || test -f {rdir}/train/weights/last.pt").ok


def launch_from_folder(node: Node, job: Job, run: MLRun) -> None:
    """Starts a run whose folder is already on the node. Training continues from its last saved epoch, if any."""
    rdir = shlex.quote(run.output_dir)
    resume = run.kind == "train" and has_saved_epoch(node, run)
    with ex.get_executor(node) as executor:
        config = _load_json(executor.run(f"cat {rdir}/config.json").stdout)
        if not config:
            raise MLError(f"The run's folder is missing from {node.name}. Start a new run instead.")
        # The old result would otherwise be read as this one's.
        result = executor.run(f"docker rm -f {shlex.quote(job.container_name)} >/dev/null 2>&1; rm -f {rdir}/result.json")
        if not result.ok:
            raise MLError(f"Can't clear the old result on {node.name}: {(result.stderr or result.stdout).strip()}")
    launch(node, job, run, {**config, "run_id": run.id, "resume": resume})


def _load_json(text: str) -> Optional[dict]:
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def read_reports(node: Node, run: MLRun) -> tuple[Optional[dict], Optional[dict]]:
    q = shlex.quote(run.output_dir)
    with ex.get_executor(node, timeout=5) as executor:
        result = executor.run(f"cat {q}/progress.json 2>/dev/null; echo; echo '\x1e'; cat {q}/result.json 2>/dev/null")
    progress, _, final = result.stdout.partition("\x1e")
    return _load_json(progress.strip()), _load_json(final.strip())


def _apply_progress(run: MLRun, progress: dict) -> None:
    run.epoch = progress.get("epoch")
    run.epochs = progress.get("epochs")
    run.history = progress.get("history", [])[-1000:]


def update_progress(node: Node, run: MLRun) -> None:
    """Brings a run's epoch and history up to date; leaves them alone if the node can't be reached."""
    try:
        progress, _ = read_reports(node, run)
    except ex.ExecutorError:
        return
    if progress:
        _apply_progress(run, progress)


def apply_reports(run: MLRun, job: Job, progress: Optional[dict], final: Optional[dict]) -> MLRun:
    if progress:
        _apply_progress(run, progress)
        if not final:
            run.metrics = {k: v for k, v in (progress.get("metrics") or {}).items() if isinstance(v, (int, float))}
    if final:
        run.status = final.get("status") if final.get("status") in ("succeeded", "failed", "cancelled") else "failed"
        run.metrics = {k: v for k, v in (final.get("metrics") or {}).items() if isinstance(v, (int, float))}
        run.summary = str(final.get("summary") or "")
        run.per_class = final.get("per_class") or []
        run.error = final.get("error")
        if final.get("history"):
            run.history = final["history"][-1000:]
        run.finished_at = job.finished_at
        run.result_loaded = run.status != "running"
        return run
    if job.status in ("succeeded", "failed"):
        # The container ended without a result: killed, out of memory, or Python never started.
        run.status = "failed"
        run.error = job.error or f"The container exited with code {job.exit_code} before reporting a result; see the logs."
        run.finished_at = job.finished_at
        run.result_loaded = True
    elif job.status == "cancelled":
        run.status = "cancelled"
        run.finished_at = job.finished_at
        run.result_loaded = True
    else:
        run.status = job.status
        if job.error:
            run.error = job.error
    return run


def list_artifacts(node: Node, run: MLRun) -> list[MLArtifact]:
    q = shlex.quote(run.output_dir)
    with ex.get_executor(node) as executor:
        result = executor.run(
            f"find {q} -type f ! -name runner.py ! -name '*.tmp' -printf '%P\\t%s\\n' 2>/dev/null | head -n 3000")
    artifacts = []
    for line in result.stdout.splitlines():
        rel, _, size = line.rpartition("\t")
        if rel:
            artifacts.append(MLArtifact(path=rel, size=int(size or 0)))
    artifacts.sort(key=lambda a: a.path)
    return artifacts


def read_artifact(node: Node, run: MLRun, rel: str) -> bytes:
    parts = rel.split("/")
    if not SAFE_REL_PATH.match(rel) or ".." in parts or "" in parts:
        raise MLError("Invalid file path.")
    with ex.get_executor(node) as executor:
        # The training container writes this folder (through its /ml mount) and could plant a
        # symlink to, say, ~/.ssh/id_rsa on the node, or turn runs/ or the run folder itself
        # into one. So anchor on the mount point, which the container can't replace, require
        # the run folder to resolve exactly where it should, and keep the file inside it.
        out = run.output_dir.rstrip("/")
        mount = posixpath.dirname(posixpath.dirname(out))
        root = f"{executor.realpath(mount).rstrip('/')}/runs/{posixpath.basename(out)}"
        if executor.realpath(out) != root:
            raise MLError("Invalid file path.")
        target = executor.realpath(f"{out}/{rel}")
        if not target.startswith(root + "/"):
            raise MLError("Invalid file path.")
        return executor.read_file(target, MAX_DOWNLOAD_BYTES)


def delete_run_files(node: Node, run: MLRun, image: str) -> None:
    """Run folders are written by root inside the container, so they're removed through docker too."""
    runs = f"{ml_root(node)}/runs"
    command = (f"docker run --rm -v {shlex.quote(runs)}:/runs --entrypoint rm {shlex.quote(image)} "
               f"-rf /runs/{shlex.quote(run.id)}")
    with ex.get_executor(node) as executor:
        result = executor.run(command, timeout=120)
    if not result.ok:
        raise DockerError((result.stderr or result.stdout).strip()[-500:] or "could not remove the run folder")


# ---------------------------------------------------------------------------
# Dataset inspection
# ---------------------------------------------------------------------------

def _dir_counts(output: str) -> Counter:
    counts: Counter = Counter()
    for line in output.splitlines():
        count, _, directory = line.strip().partition(" ")
        if count.isdigit():
            counts[directory.strip().removeprefix("./")] += int(count)
    return counts


def _count_under(counts: Counter, rel: str) -> int:
    rel = posixpath.normpath(rel).removeprefix("./")
    if rel == ".":
        return sum(counts.values())
    return sum(c for d, c in counts.items() if d == rel or d.startswith(rel + "/"))


def inspect_dataset(node: Node, dataset: MLDataset, now: str) -> DatasetInspection:
    path = host_path(node, dataset.path)
    q = shlex.quote(path)
    fail = lambda msg: DatasetInspection(ok=False, message=msg, checked_at=now)  # noqa: E731
    with ex.get_executor(node) as executor:
        if dataset.format == "csv":
            result = executor.run(f"test -f {q} || {{ echo __MISSING__; exit 0; }}; head -n 1 {q}; wc -l < {q}")
            if "__MISSING__" in result.stdout or not result.ok:
                return fail(f"{path} is not a file on {node.name}.")
            lines = result.stdout.splitlines()
            columns = next(csv.reader([lines[0]])) if lines else []
            rows = max(int(lines[-1].strip() or 1) - 1, 0) if len(lines) > 1 else 0
            info = DatasetInspection(ok=True, checked_at=now, columns=columns, total=rows, splits={"all": rows})
            if dataset.target_column and dataset.target_column not in columns:
                info.ok = False
                info.message = f"Column {dataset.target_column!r} is not in the header ({', '.join(columns)})."
            elif dataset.target_column:
                idx = columns.index(dataset.target_column) + 1
                values = executor.run(f"tail -n +2 {q} | cut -d, -f{idx} | sort -u | head -n 1001").stdout.split()
                if 1 < len(values) <= 1000 and not all(_is_number(v) for v in values):
                    info.classes = values
                info.message = f"{rows} rows, {len(columns)} columns"
            else:
                info.message = f"{rows} rows; set the target column to train on it."
            return info

        result = executor.run(
            f"cd {q} 2>/dev/null || {{ echo __MISSING__; exit 0; }}; "
            f"echo __YAML__; cat {shlex.quote(dataset.data_yaml)} 2>/dev/null || echo __NOYAML__; "
            f"echo __COUNTS__; find . {IMAGE_FIND} -type f 2>/dev/null | sed 's|/[^/]*$||' | sort | uniq -c; "
            f"echo __LABELS__; find . -path '*labels*' -name '*.txt' -type f 2>/dev/null | wc -l",
            timeout=120,
        )
    out = result.stdout
    if "__MISSING__" in out.split("__YAML__")[0]:
        return fail(f"{path} is not a folder on {node.name} (or the SSH user can't read it).")
    yaml_text = out.split("__YAML__", 1)[1].split("__COUNTS__", 1)[0].strip()
    counts = _dir_counts(out.split("__COUNTS__", 1)[1].split("__LABELS__", 1)[0])
    labels = int((out.split("__LABELS__", 1)[1].strip() or "0").split()[0])
    total = sum(counts.values())

    if dataset.format == "imagefolder":
        top = Counter()
        for d, c in counts.items():
            top[d.split("/")[0]] += c
        if any(s in top for s in ("train", "val", "test")):
            classes = sorted({d.split("/")[1] for d in counts if d.startswith("train/") and d.count("/") >= 1})
            splits = {s: top[s] for s in ("train", "val", "test") if s in top}
        else:
            classes = sorted(d for d in top if d != ".")
            splits = {"all": total}
        info = DatasetInspection(ok=bool(classes) and total > 0, checked_at=now, classes=classes, splits=splits, total=total)
        info.message = (f"{total} images in {len(classes)} classes" if info.ok
                        else "No class folders with images found (expected train/<class>/*.jpg or <class>/*.jpg).")
        return info

    # YOLO
    if yaml_text == "__NOYAML__" or not yaml_text:
        return fail(f"{dataset.data_yaml} not found in {path}.")
    try:
        data = yaml.safe_load(yaml_text) or {}
    except yaml.YAMLError as e:
        return fail(f"{dataset.data_yaml} is not valid YAML: {e}")
    names = data.get("names") or {}
    classes = [str(v) for _, v in sorted(names.items())] if isinstance(names, dict) else [str(n) for n in names]
    base = str(data.get("path") or ".")
    if base.startswith("/"):
        base = posixpath.relpath(base, path) if base == path or base.startswith(path + "/") else "."
    splits = {}
    for split in ("train", "val", "test"):
        value = data.get(split)
        if not value:
            continue
        entries = value if isinstance(value, list) else [value]
        n = 0
        for entry in entries:
            entry = str(entry)
            if entry.startswith("/"):
                entry = posixpath.relpath(entry, path) if entry.startswith(path + "/") else entry
            n += _count_under(counts, posixpath.join(base, entry)) if not entry.endswith(".txt") else 0
        splits[split] = n
    info = DatasetInspection(ok=True, checked_at=now, classes=classes, splits=splits, total=total)
    problems = []
    if not classes:
        problems.append("data.yaml has no class names")
    if data.get("nc") is not None and int(data["nc"]) != len(classes):
        problems.append(f"nc is {data['nc']} but {len(classes)} names are listed")
    if not splits.get("train"):
        problems.append("no training images found at the data.yaml train path")
    if labels == 0:
        problems.append("no label .txt files found under a labels/ folder")
    if problems:
        info.ok = False
        info.message = "; ".join(problems).capitalize() + "."
    else:
        info.message = (f"{len(classes)} classes; " + ", ".join(f"{k} {v}" for k, v in splits.items())
                        + f" images; {labels} label files")
    return info


def _is_number(value: str) -> bool:
    try:
        float(value)
        return True
    except ValueError:
        return False


def default_name(plan: MLPlan, kind: str, sahi: bool) -> str:
    label = {"train": "Train", "val": "Validate", "test": "Test", "predict": "Predict", "export": "Export"}[kind]
    return f"{label}{' (SAHI)' if sahi else ''}: {plan.name}"[:80]

