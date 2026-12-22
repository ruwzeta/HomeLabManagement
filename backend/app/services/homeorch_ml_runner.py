#!/usr/bin/env python3
"""
HomeOrch ML runner. HomeOrch copies this file into a run's folder on a node and
runs it inside the job container (the Ultralytics image, which has PyTorch):

    python runner.py config.json

It trains, validates, tests, predicts or exports, and reports through two files
next to the config, which HomeOrch reads back over SSH:

- ``progress.json``: the current epoch and the metrics history, rewritten every epoch.
- ``result.json``: written once at the end with the status, final metrics and a summary.

Training also keeps ``resume.pt``, everything needed to go on from the last finished epoch.
A run started again with ``"resume": true`` in its config picks up from there.

Only the standard library is imported at the top so that a broken environment
still produces a result.json explaining what went wrong.
"""
import csv
import json
import math
import os
import random
import shutil
import signal
import subprocess
import sys
import time
import traceback
from pathlib import Path

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff", ".dng", ".mpo", ".heic"}
VIDEO_EXTS = {".mp4", ".avi", ".mov", ".mkv", ".m4v", ".webm", ".mpg", ".mpeg", ".wmv"}
MAX_SAVED_PREDICTIONS = 2000  # images whose boxes are kept in predictions.json


def log(msg):
    print(f"[homeorch] {msg}", flush=True)


def write_json(path, data):
    path = Path(path)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, default=str))
    os.replace(tmp, path)


def clean_metrics(values, prefix=""):
    out = {}
    for key, value in (values or {}).items():
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            out[prefix + str(key)] = round(number, 6)
    return out


class Reporter:
    def __init__(self, out_dir, resume=False):
        self.out = Path(out_dir)
        self.history = []
        self.started = time.time()
        if resume:
            try:
                earlier = json.loads((self.out / "progress.json").read_text())
                self.history = earlier.get("history", [])
                self.started -= earlier.get("elapsed_s", 0)
            except (OSError, ValueError):
                log("no earlier progress to continue; the metrics history starts here")

    def progress(self, epoch, epochs, metrics):
        # An epoch that was reported but not saved before a stop is trained, and reported, again.
        self.history = [h for h in self.history if h["epoch"] < epoch]
        self.history.append({"epoch": epoch, **metrics})
        write_json(self.out / "progress.json", {
            "epoch": epoch, "epochs": epochs, "metrics": metrics,
            "history": self.history[-1000:], "elapsed_s": round(time.time() - self.started, 1),
        })

    def finish(self, status, metrics=None, summary="", per_class=None, error=None):
        write_json(self.out / "result.json", {
            "status": status, "metrics": metrics or {}, "summary": summary, "per_class": per_class or [],
            "history": self.history[-1000:], "error": error, "elapsed_s": round(time.time() - self.started, 1),
        })


# ---------------------------------------------------------------------------
# Datasets
# ---------------------------------------------------------------------------

def _swap_prefix(value, host, mount):
    if isinstance(value, list):
        return [_swap_prefix(v, host, mount) for v in value]
    if isinstance(value, str) and host and (value == host or value.startswith(host.rstrip("/") + "/")):
        return mount + value[len(host.rstrip("/")):]
    return value


def prepare_data_yaml(cfg, out_dir):
    """Copies the dataset's data.yaml with its paths pointed at the container mount (/data)."""
    import yaml

    src = Path("/data") / cfg["data_yaml"]
    data = yaml.safe_load(src.read_text()) or {}
    host = cfg.get("dataset_host_path", "")
    base = data.get("path")
    if not base:
        data["path"] = str(src.parent)
    elif str(base).startswith("/"):
        data["path"] = _swap_prefix(str(base), host, "/data")
    else:
        data["path"] = str((src.parent / str(base)).resolve())
    for split in ("train", "val", "test", "minival"):
        if split in data:
            data[split] = _swap_prefix(data[split], host, "/data")
    data.pop("download", None)  # never try to download into a read-only mount
    target = Path(out_dir) / "data.yaml"
    target.write_text(yaml.safe_dump(data, sort_keys=False))
    return str(target), data


def list_images(path):
    path = Path(path)
    if path.is_file():
        if path.suffix.lower() == ".txt":  # Ultralytics image list
            return [Path(line.strip()) for line in path.read_text().splitlines() if line.strip()]
        return [path]
    return sorted(p for p in path.rglob("*") if p.suffix.lower() in IMAGE_EXTS)


def split_images(data, split):
    entries = data.get(split)
    if not entries:
        return []
    base = Path(data["path"])
    images = []
    for entry in entries if isinstance(entries, list) else [entries]:
        p = Path(entry)
        images += list_images(p if p.is_absolute() else base / p)
    return images


def label_path(image):
    parts = str(image).rsplit("/images/", 1)
    stem = Path(image).with_suffix(".txt").name
    if len(parts) == 2:
        return Path(parts[0]) / "labels" / Path(parts[1]).with_suffix(".txt")
    return Path(image).parent / stem


# ---------------------------------------------------------------------------
# Ultralytics (YOLO26, YOLO11, ...)
# ---------------------------------------------------------------------------

def ultralytics_device(cfg):
    return "cpu" if cfg["device"] == "cpu" else cfg["device"]


def per_class_metrics(metrics, names):
    rows = []
    box = getattr(metrics, "box", None)
    if box is None or not hasattr(box, "ap_class_index"):
        return rows
    try:
        for i, cls in enumerate(box.ap_class_index):
            p, r, ap50, ap = box.class_result(i)
            rows.append({"class": names.get(int(cls), str(cls)), "precision": round(float(p), 4),
                         "recall": round(float(r), 4), "map50": round(float(ap50), 4), "map50_95": round(float(ap), 4)})
    except Exception as e:  # noqa: BLE001 - per-class rows are a bonus
        log(f"per-class metrics unavailable: {e}")
    return rows


def resume_file(out):
    # Ultralytics overwrites its own last.pt in place, so a kill mid-write can break it: resume.pt comes first.
    for path in (out / "resume.pt", out / "train" / "weights" / "last.pt"):
        if path.exists():
            return path
    raise RuntimeError("There is no saved epoch to resume from. Start the training again.")


def keep_for_resume(out, write):
    """Replaces resume.pt in one step, so a stop at any moment leaves a complete file."""
    tmp = out / "resume.tmp"
    write(tmp)
    os.replace(tmp, out / "resume.pt")


def run_ultralytics(cfg, out, reporter):
    from ultralytics import YOLO

    os.chdir(cfg["models_dir"])  # base weights download and cache here
    kind = cfg["kind"]
    resume = kind == "train" and cfg.get("resume")
    model = YOLO(str(resume_file(out)) if resume else cfg["model"], task=cfg["task"])
    params = cfg["params"]
    device = ultralytics_device(cfg)
    imgsz = cfg.get("imgsz") or params["imgsz"]
    data = None
    data_dict = {}
    if kind in ("train", "val", "test"):
        if cfg["task"] == "classify":
            data = "/data"
        else:
            data, data_dict = prepare_data_yaml(cfg, out)

    if kind == "train":
        unpublished = []  # set once Ultralytics has written last.pt for the current epoch

        def on_epoch_end(trainer):
            if trainer.epoch + 1 > trainer.epochs:
                return  # the final validation of best.pt fires this hook once more
            metrics = clean_metrics(trainer.label_loss_items(trainer.tloss, prefix="train"))
            metrics.update(clean_metrics(trainer.metrics))
            metrics.update(clean_metrics({f"lr/pg{i}": x["lr"] for i, x in enumerate(trainer.optimizer.param_groups)}))
            reporter.progress(trainer.epoch + 1, trainer.epochs, metrics)
            # Only after the report: an epoch in resume.pt isn't trained again, so its metrics must be on disk.
            if unpublished:
                unpublished.clear()
                keep_for_resume(out, lambda tmp: shutil.copyfile(trainer.last, tmp))

        model.add_callback("on_fit_epoch_end", on_epoch_end)
        model.add_callback("on_model_save", lambda trainer: unpublished.append(True))
        train_args = {k: v for k, v in params.items() if k not in ("val_fraction", "test_fraction", "extra")}
        train_args.update(params.get("extra", {}))
        train_args.update(imgsz=imgsz, data=data, device=device, project=str(out), name="train", exist_ok=True,
                          plots=True, verbose=True)
        if resume:
            train_args = {"resume": True, "device": device}  # the checkpoint holds the rest
        model.train(**train_args)
        trainer = model.trainer
        weights = Path(trainer.save_dir) / "weights"
        (out / "weights").mkdir(exist_ok=True)
        for name in ("best.pt", "last.pt"):
            if (weights / name).exists():
                shutil.copy2(weights / name, out / "weights" / name)
        final = clean_metrics(trainer.metrics)
        names = model.names if isinstance(model.names, dict) else dict(enumerate(model.names))
        per_class = per_class_metrics(getattr(trainer.validator, "metrics", None), names) if trainer.validator else []
        return final, _summary(cfg["task"], final, f"Trained {trainer.epoch + 1} epochs"), per_class

    if kind in ("val", "test"):
        if cfg["sahi"]["enabled"] and cfg["task"] == "detect":
            return sahi_evaluate(cfg, out, data_dict, kind)
        split = kind
        if kind == "test" and cfg["task"] != "classify" and not data_dict.get("test"):
            raise RuntimeError("The dataset's data.yaml has no test split.")
        metrics = model.val(data=data, split=split, imgsz=imgsz, batch=max(params["batch"], 1),
                            iou=cfg["iou"], device=device, project=str(out), name=kind, exist_ok=True, plots=True)
        final = clean_metrics(metrics.results_dict)
        final.update(clean_metrics(metrics.speed, prefix="speed_ms/"))
        names = metrics.names if isinstance(metrics.names, dict) else dict(enumerate(metrics.names))
        return final, _summary(cfg["task"], final, f"{kind.capitalize()} split"), per_class_metrics(metrics, names)

    if kind == "predict":
        if cfg["sahi"]["enabled"]:
            return sahi_predict(cfg, out)
        return ultralytics_predict(model, cfg, out, imgsz, device)

    if kind == "export":
        exported = model.export(format=cfg["export_format"], imgsz=imgsz, device=device)
        target = out / "export"
        target.mkdir(exist_ok=True)
        src = Path(str(exported))
        dest = target / src.name
        if src.is_dir():
            shutil.copytree(src, dest, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dest)
        return {}, f"Exported to {cfg['export_format']}: export/{src.name}", []
    raise RuntimeError(f"Unknown run kind {kind}")


def _summary(task, metrics, prefix):
    keys = {
        "detect": [("metrics/mAP50-95(B)", "mAP50-95"), ("metrics/mAP50(B)", "mAP50"),
                   ("metrics/precision(B)", "P"), ("metrics/recall(B)", "R")],
        "segment": [("metrics/mAP50-95(M)", "mask mAP50-95"), ("metrics/mAP50-95(B)", "box mAP50-95")],
        "pose": [("metrics/mAP50-95(P)", "pose mAP50-95"), ("metrics/mAP50-95(B)", "box mAP50-95")],
        "obb": [("metrics/mAP50-95(B)", "mAP50-95"), ("metrics/mAP50(B)", "mAP50")],
        "classify": [("metrics/accuracy_top1", "top-1"), ("metrics/accuracy_top5", "top-5")],
    }.get(task, [])
    parts = [f"{label} {metrics[k]:.3f}" for k, label in keys if k in metrics]
    return f"{prefix}: {', '.join(parts)}" if parts else prefix


def _prediction_sources(source):
    src = Path(source)
    if src.is_file():
        return [src]
    return sorted(p for p in src.rglob("*") if p.suffix.lower() in IMAGE_EXTS | VIDEO_EXTS)


def ultralytics_predict(model, cfg, out, imgsz, device):
    counts = {}
    saved = []
    frames = 0
    for result in model.predict(source=cfg["source"], conf=cfg["conf"], iou=cfg["iou"], imgsz=imgsz, device=device,
                                save=True, project=str(out), name="predict", exist_ok=True, stream=True, verbose=False):
        frames += 1
        names = result.names
        boxes = []
        if result.boxes is not None:
            for xyxy, conf, cls in zip(result.boxes.xyxy.tolist(), result.boxes.conf.tolist(), result.boxes.cls.tolist()):
                name = names[int(cls)]
                counts[name] = counts.get(name, 0) + 1
                boxes.append({"class": name, "confidence": round(conf, 4), "box": [round(v, 1) for v in xyxy]})
        elif result.probs is not None:
            top = int(result.probs.top1)
            counts[names[top]] = counts.get(names[top], 0) + 1
            boxes.append({"class": names[top], "confidence": round(float(result.probs.top1conf), 4)})
        if len(saved) < MAX_SAVED_PREDICTIONS:
            saved.append({"file": os.path.relpath(result.path, cfg["source"]) if os.path.isdir(cfg["source"])
                          else os.path.basename(result.path), "detections": boxes})
        if frames % 50 == 0:
            log(f"{frames} frames done")
    write_json(out / "predictions.json", {"counts": counts, "images": saved})
    total = sum(counts.values())
    metrics = {"frames": frames, "detections": total}
    metrics.update({f"count/{k}": v for k, v in counts.items()})
    top = ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1])[:6])
    return metrics, f"{frames} images/frames, {total} detections" + (f" ({top})" if top else ""), []


# ---------------------------------------------------------------------------
# SAHI sliced inference
# ---------------------------------------------------------------------------

def ensure_package(module, package=None):
    """Installs a package the image doesn't ship (sahi, onnx) the first time a run needs it."""
    try:
        __import__(module)
    except ImportError:
        log(f"installing {package or module} (first run that needs it on this image)...")
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--no-cache-dir", package or module], check=True)


def ensure_sahi():
    ensure_package("sahi")


def sahi_model(cfg, conf=None):
    ensure_sahi()
    from sahi import AutoDetectionModel

    os.chdir(cfg["models_dir"])
    device = "cpu" if cfg["device"] == "cpu" else f"cuda:{cfg['device'].split(',')[0]}"
    return AutoDetectionModel.from_pretrained(
        model_type="ultralytics", model_path=cfg["model"], confidence_threshold=cfg["conf"] if conf is None else conf, device=device,
        image_size=cfg.get("imgsz") or cfg["params"]["imgsz"],
    )


def sliced(det_model, image, sahi_cfg):
    from sahi.predict import get_sliced_prediction

    return get_sliced_prediction(
        str(image), det_model,
        slice_height=sahi_cfg["slice_height"], slice_width=sahi_cfg["slice_width"],
        overlap_height_ratio=sahi_cfg["overlap_height_ratio"], overlap_width_ratio=sahi_cfg["overlap_width_ratio"],
        perform_standard_pred=sahi_cfg["perform_standard_pred"], postprocess_type=sahi_cfg["postprocess_type"],
        postprocess_match_metric=sahi_cfg["postprocess_match_metric"],
        postprocess_match_threshold=sahi_cfg["postprocess_match_threshold"], verbose=0,
    )


def sahi_predict(cfg, out):
    det_model = sahi_model(cfg)
    sources = _prediction_sources(cfg["source"])
    videos = [s for s in sources if s.suffix.lower() in VIDEO_EXTS]
    images = [s for s in sources if s.suffix.lower() in IMAGE_EXTS]
    if not images:
        raise RuntimeError("SAHI runs on images; no images found at the source." +
                           (" Turn SAHI off to predict on videos." if videos else ""))
    if videos:
        log(f"skipping {len(videos)} video(s): SAHI runs on images only")
    visuals = out / "predict"
    visuals.mkdir(exist_ok=True)
    counts, saved = {}, []
    base = cfg["source"] if os.path.isdir(cfg["source"]) else os.path.dirname(cfg["source"])
    for n, image in enumerate(images, start=1):
        result = sliced(det_model, image, cfg["sahi"])
        boxes = []
        for p in result.object_prediction_list:
            name = p.category.name
            counts[name] = counts.get(name, 0) + 1
            boxes.append({"class": name, "confidence": round(float(p.score.value), 4),
                          "box": [round(float(v), 1) for v in p.bbox.to_xyxy()]})
        rel = os.path.relpath(image, base)
        if n <= MAX_SAVED_PREDICTIONS:
            saved.append({"file": rel, "detections": boxes})
            result.export_visuals(export_dir=str(visuals), file_name=Path(rel).with_suffix("").as_posix().replace("/", "__"),
                                  hide_conf=False, rect_th=2, text_size=0.5)
        if n % 10 == 0 or n == len(images):
            log(f"SAHI: {n}/{len(images)} images, {sum(counts.values())} detections so far")
    write_json(out / "predictions.json", {"counts": counts, "images": saved, "sahi": cfg["sahi"]})
    total = sum(counts.values())
    metrics = {"images": len(images), "detections": total}
    metrics.update({f"count/{k}": v for k, v in counts.items()})
    top = ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1])[:6])
    s = cfg["sahi"]
    return metrics, (f"SAHI {s['slice_width']}x{s['slice_height']} slices: {len(images)} images, {total} detections"
                     + (f" ({top})" if top else "")), []


def match_predictions(pred_cls, true_cls, iou, thresholds):
    """Which predictions are true positives at each IoU threshold (same matching as Ultralytics)."""
    import numpy as np

    correct = np.zeros((len(pred_cls), len(thresholds)), dtype=bool)
    if not len(pred_cls) or not len(true_cls):
        return correct
    iou = iou * (true_cls[:, None] == pred_cls[None, :])
    for i, t in enumerate(thresholds):
        matches = np.array(np.nonzero(iou >= t)).T
        if matches.shape[0]:
            if matches.shape[0] > 1:
                matches = matches[iou[matches[:, 0], matches[:, 1]].argsort()[::-1]]
                matches = matches[np.unique(matches[:, 1], return_index=True)[1]]
                matches = matches[np.unique(matches[:, 0], return_index=True)[1]]
            correct[matches[:, 1].astype(int), i] = True
    return correct


def box_iou(a, b):
    import numpy as np

    if not len(a) or not len(b):
        return np.zeros((len(a), len(b)))
    lt = np.maximum(a[:, None, :2], b[None, :, :2])
    rb = np.minimum(a[:, None, 2:], b[None, :, 2:])
    inter = np.clip(rb - lt, 0, None).prod(2)
    area_a = (a[:, 2:] - a[:, :2]).prod(1)
    area_b = (b[:, 2:] - b[:, :2]).prod(1)
    return inter / (area_a[:, None] + area_b[None, :] - inter + 1e-9)


def read_yolo_labels(path, width, height):
    import numpy as np

    rows = []
    if path.exists():
        for line in path.read_text().splitlines():
            parts = line.split()
            if len(parts) >= 5:
                c, x, y, w, h = int(float(parts[0])), *map(float, parts[1:5])
                rows.append([c, (x - w / 2) * width, (y - h / 2) * height, (x + w / 2) * width, (y + h / 2) * height])
    return np.array(rows, dtype=float).reshape(-1, 5)


def sahi_evaluate(cfg, out, data, split):
    """mAP of SAHI sliced predictions against the YOLO labels of a split."""
    import numpy as np
    from PIL import Image
    from ultralytics.utils.metrics import ap_per_class

    images = split_images(data, split)
    if not images:
        raise RuntimeError(f"The dataset has no {split} images.")
    names = data.get("names", {})
    names = names if isinstance(names, dict) else dict(enumerate(names))
    name_to_id = {v: int(k) for k, v in names.items()}
    # mAP needs low-confidence boxes too (Ultralytics validates at 0.001); 0.01 keeps SAHI's merging fast.
    det_model = sahi_model(cfg, conf=min(cfg["conf"], 0.01))
    thresholds = np.linspace(0.5, 0.95, 10)
    stats_tp, stats_conf, stats_pred, stats_target = [], [], [], []
    for n, image in enumerate(images, start=1):
        with Image.open(image) as im:
            width, height = im.size
        labels = read_yolo_labels(label_path(image), width, height)
        result = sliced(det_model, image, cfg["sahi"])
        preds = sorted(result.object_prediction_list, key=lambda p: -p.score.value)
        pred_box = np.array([p.bbox.to_xyxy() for p in preds], dtype=float).reshape(-1, 4)
        pred_conf = np.array([p.score.value for p in preds], dtype=float)
        pred_cls = np.array([name_to_id.get(p.category.name, p.category.id) for p in preds], dtype=float)
        correct = match_predictions(pred_cls, labels[:, 0], box_iou(labels[:, 1:], pred_box), thresholds)
        stats_tp.append(correct)
        stats_conf.append(pred_conf)
        stats_pred.append(pred_cls)
        stats_target.append(labels[:, 0])
        if n % 10 == 0 or n == len(images):
            log(f"SAHI {split}: {n}/{len(images)} images")
    tp = np.concatenate(stats_tp, 0)
    conf = np.concatenate(stats_conf, 0)
    pred_cls = np.concatenate(stats_pred, 0)
    target_cls = np.concatenate(stats_target, 0)
    if not len(target_cls):
        raise RuntimeError(f"The {split} split has no labels.")
    if not len(conf):
        metrics = {"metrics/precision(B)": 0.0, "metrics/recall(B)": 0.0, "metrics/mAP50(B)": 0.0, "metrics/mAP50-95(B)": 0.0}
        return metrics, f"SAHI {split}: no detections", []
    res = ap_per_class(tp, conf, pred_cls, target_cls, plot=True, save_dir=out, names=names, prefix=f"sahi_{split}_")
    p, r, ap, classes = res[2], res[3], res[5], res[6]
    metrics = {
        "metrics/precision(B)": float(p.mean()), "metrics/recall(B)": float(r.mean()),
        "metrics/mAP50(B)": float(ap[:, 0].mean()), "metrics/mAP50-95(B)": float(ap.mean()),
        "images": len(images), "instances": int(len(target_cls)),
    }
    per_class = [{"class": names.get(int(c), str(c)), "precision": round(float(p[i]), 4), "recall": round(float(r[i]), 4),
                  "map50": round(float(ap[i, 0]), 4), "map50_95": round(float(ap[i].mean()), 4)}
                 for i, c in enumerate(classes)]
    return clean_metrics(metrics), _summary("detect", metrics, f"SAHI sliced {split}"), per_class


# ---------------------------------------------------------------------------
# Custom PyTorch networks (sequential, built from the plan's layer list)
# ---------------------------------------------------------------------------

def build_network(layers, input_shape):
    import torch
    from torch import nn

    x = torch.zeros(1, *input_shape)
    modules = []
    for spec in layers:
        t = spec["type"]
        if t == "linear":
            m = nn.Linear(x.shape[-1], spec["out_features"])
        elif t == "conv2d":
            m = nn.Conv2d(x.shape[1], spec["out_channels"], spec["kernel_size"], spec["stride"], spec["padding"])
        elif t == "maxpool2d":
            m = nn.MaxPool2d(spec["kernel_size"], spec["stride"], spec["padding"])
        elif t == "avgpool2d":
            m = nn.AvgPool2d(spec["kernel_size"], spec["stride"], spec["padding"])
        elif t == "adaptiveavgpool2d":
            m = nn.AdaptiveAvgPool2d(spec["output_size"])
        elif t == "flatten":
            m = nn.Flatten()
        elif t == "batchnorm1d":
            m = nn.BatchNorm1d(x.shape[1])
        elif t == "batchnorm2d":
            m = nn.BatchNorm2d(x.shape[1])
        elif t == "dropout":
            m = nn.Dropout(spec["p"])
        elif t == "softmax":
            m = nn.Softmax(dim=1)
        else:
            m = {"relu": nn.ReLU, "leakyrelu": nn.LeakyReLU, "gelu": nn.GELU, "silu": nn.SiLU,
                 "sigmoid": nn.Sigmoid, "tanh": nn.Tanh}[t]()
        m.eval()
        with torch.no_grad():
            x = m(x)
        modules.append(m)
    return nn.Sequential(*modules)


def _split_indices(n, val_fraction, test_fraction, seed):
    idx = list(range(n))
    random.Random(seed).shuffle(idx)
    n_test = int(n * test_fraction)
    n_val = int(n * val_fraction)
    return {"test": idx[:n_test], "val": idx[n_test:n_test + n_val], "train": idx[n_test + n_val:]}


def load_csv(path, target, task, feature_columns=None, classes=None, norm=None):
    import torch

    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise RuntimeError("The CSV file has no rows.")
    if target not in rows[0]:
        raise RuntimeError(f"Column {target!r} is not in the CSV (columns: {', '.join(rows[0])}).")
    if feature_columns is None:
        feature_columns = []
        for col in rows[0]:
            if col == target:
                continue
            try:
                [float(r[col]) for r in rows[:200] if r[col] != ""]
                feature_columns.append(col)
            except ValueError:
                log(f"skipping non-numeric column {col!r}")
    X = torch.tensor([[float(r[c] or 0) for c in feature_columns] for r in rows], dtype=torch.float32)
    if norm is None:
        norm = {"mean": X.mean(0).tolist(), "std": (X.std(0) + 1e-8).tolist()}
    X = (X - torch.tensor(norm["mean"])) / torch.tensor(norm["std"])
    y = None
    if target in rows[0] and rows[0][target] != "":
        if task == "classify":
            if classes is None:
                classes = sorted({r[target] for r in rows})
            lookup = {c: i for i, c in enumerate(classes)}
            y = torch.tensor([lookup.get(r[target], -1) for r in rows], dtype=torch.long)
        else:
            # Targets are standardised too so the loss is well scaled; metrics and predictions undo it.
            y = torch.tensor([[float(r[target])] for r in rows], dtype=torch.float32)
            if "y_mean" not in norm:
                norm = {**norm, "y_mean": float(y.mean()), "y_std": float(y.std()) + 1e-8}
            y = (y - norm["y_mean"]) / norm["y_std"]
    return rows, X, y, feature_columns, classes, norm


def image_transform(input_shape, train=False):
    from torchvision import transforms

    c, h, w = input_shape
    steps = [transforms.Resize((h, w))]
    if c == 1:
        steps.append(transforms.Grayscale(1))
    if train:
        steps.append(transforms.RandomHorizontalFlip())
    steps.append(transforms.ToTensor())
    return transforms.Compose(steps)


def image_datasets(cfg):
    """ImageFolder datasets per split: train/ val/ test/ folders if present, else a random split."""
    import torch
    from torchvision.datasets import ImageFolder

    root = Path("/data")
    shape = cfg["input_shape"]
    params = cfg["params"]
    if (root / "train").is_dir():
        sets = {"train": ImageFolder(root / "train", image_transform(shape, train=True))}
        classes = sets["train"].classes
        for split in ("val", "test"):
            if (root / split).is_dir():
                sets[split] = ImageFolder(root / split, image_transform(shape))
        return sets, classes
    full = ImageFolder(root, image_transform(shape))
    parts = _split_indices(len(full), params["val_fraction"], params["test_fraction"], params["seed"])
    return {k: torch.utils.data.Subset(full, v) for k, v in parts.items() if v}, full.classes


def torch_device(cfg):
    import torch

    if cfg["device"] != "cpu" and torch.cuda.is_available():
        return torch.device(f"cuda:{cfg['device'].split(',')[0]}")
    if cfg["device"] != "cpu":
        log("CUDA not available in the container; using the CPU")
    return torch.device("cpu")


def evaluate(net, loader, task, device, n_classes=0, y_std=1.0):
    import torch
    from torch import nn

    loss_fn = nn.CrossEntropyLoss() if task == "classify" else nn.MSELoss()
    net.eval()
    total, loss_sum, correct, abs_err, sq_err = 0, 0.0, 0, 0.0, 0.0
    ys, preds = [], []
    confusion = [[0] * n_classes for _ in range(n_classes)]
    with torch.no_grad():
        for xb, yb in loader:
            xb, yb = xb.to(device), yb.to(device)
            out = net(xb)
            loss_sum += loss_fn(out, yb).item() * len(xb)
            total += len(xb)
            if task == "classify":
                pred = out.argmax(1)
                correct += (pred == yb).sum().item()
                for t, p in zip(yb.tolist(), pred.tolist()):
                    confusion[t][p] += 1
            else:
                abs_err += (out - yb).abs().sum().item()
                sq_err += ((out - yb) ** 2).sum().item()
                ys += yb.view(-1).tolist()
                preds += out.view(-1).tolist()
    if not total:
        return {}, confusion
    metrics = {"loss": loss_sum / total}
    if task == "classify":
        metrics["accuracy"] = correct / total
    else:
        mean = sum(ys) / len(ys)
        ss_tot = sum((y - mean) ** 2 for y in ys)
        metrics["r2"] = 1 - sq_err / ss_tot if ss_tot else 0.0
        metrics["mae"] = abs_err / total * y_std
        metrics["rmse"] = math.sqrt(sq_err / total) * y_std
    return metrics, confusion


def run_pytorch(cfg, out, reporter):
    import torch
    from torch import nn
    from torch.utils.data import DataLoader, Subset, TensorDataset

    kind, task, params = cfg["kind"], cfg["task"], cfg["params"]
    torch.manual_seed(params["seed"])
    device = torch_device(cfg)
    log(f"device: {device}")
    checkpoint = None
    resume = kind == "train" and cfg.get("resume")
    if resume or kind != "train" or cfg.get("model_is_checkpoint"):
        # weights_only: a checkpoint is plain tensors, lists and numbers, and a full unpickle
        # would run any code hidden in a weights file picked from the node.
        checkpoint = torch.load(resume_file(out) if resume else cfg["model"], map_location="cpu", weights_only=True)
    layers = checkpoint["layers"] if checkpoint else cfg["layers"]
    input_shape = checkpoint["input_shape"] if checkpoint else cfg["input_shape"]
    net = build_network(layers, input_shape)
    if checkpoint:
        net.load_state_dict(checkpoint["state_dict"])
    net.to(device)
    log(f"network: {sum(p.numel() for p in net.parameters()):,} parameters\n{net}")

    if kind == "export":
        net.eval().cpu()
        example = torch.zeros(1, *input_shape)
        target = out / "export"
        target.mkdir(exist_ok=True)
        if cfg["export_format"] == "torchscript":
            path = target / "model.torchscript"
            torch.jit.trace(net, example).save(str(path))
        elif cfg["export_format"] == "onnx":
            ensure_package("onnx")
            path = target / "model.onnx"
            torch.onnx.export(net, example, str(path), input_names=["input"], output_names=["output"],
                              dynamic_axes={"input": {0: "batch"}, "output": {0: "batch"}}, dynamo=False)
        else:
            raise RuntimeError("Custom networks export to onnx or torchscript.")
        write_json(target / "classes.json", {"classes": checkpoint.get("classes"), "input_shape": input_shape,
                                             "norm": checkpoint.get("norm"), "features": checkpoint.get("feature_columns")})
        return {}, f"Exported to {cfg['export_format']}: export/{path.name}", []

    is_csv = cfg["dataset_format"] == "csv"
    classes = checkpoint.get("classes") if checkpoint else None
    norm = checkpoint.get("norm") if checkpoint else None
    features = checkpoint.get("feature_columns") if checkpoint else None

    if kind == "predict":
        return pytorch_predict(net, cfg, out, device, input_shape, classes, norm, features)

    if is_csv:
        _, X, y, features, classes, norm = load_csv(cfg["csv_file"], cfg["target_column"], task, features, classes, norm)
        if X.shape[1] != input_shape[0]:
            raise RuntimeError(f"The CSV has {X.shape[1]} numeric feature columns but the input shape is {input_shape}.")
        full = TensorDataset(X, y)
        parts = _split_indices(len(full), params["val_fraction"], params["test_fraction"], params["seed"])
        sets = {k: Subset(full, v) for k, v in parts.items() if v}
    else:
        sets, folder_classes = image_datasets(cfg)
        if classes and list(classes) != list(folder_classes):
            raise RuntimeError(f"The checkpoint's classes {classes} don't match the dataset's {folder_classes}.")
        classes = folder_classes
    n_classes = len(classes) if task == "classify" and classes else 0
    y_std = (norm or {}).get("y_std", 1.0)
    batch = max(params["batch"], 1)
    loader = lambda split, shuffle=False: DataLoader(  # noqa: E731
        sets[split], batch_size=batch, shuffle=shuffle, num_workers=0 if is_csv else params["workers"])

    if kind in ("val", "test"):
        if kind not in sets:
            raise RuntimeError(f"The dataset has no {kind} split. Add a {kind}/ folder or set a {kind} fraction in the plan.")
        metrics, confusion = evaluate(net, loader(kind), task, device, n_classes, y_std)
        per_class = []
        for i, name in enumerate(classes if task == "classify" else []):
            row_total = sum(confusion[i])
            col_total = sum(r[i] for r in confusion)
            per_class.append({"class": name, "support": row_total,
                              "recall": round(confusion[i][i] / row_total, 4) if row_total else 0,
                              "precision": round(confusion[i][i] / col_total, 4) if col_total else 0})
        if confusion:
            write_json(out / f"confusion_{kind}.json", {"classes": classes, "matrix": confusion})
        return clean_metrics(metrics), _torch_summary(task, metrics, kind.capitalize()), per_class

    # train
    if "train" not in sets:
        raise RuntimeError("The dataset has no training data.")
    opt_name = params["optimizer"] if params["optimizer"] != "auto" else "AdamW"
    lr = params["lr0"] if params["optimizer"] != "auto" else min(params["lr0"], 0.001)
    optimizer = {"SGD": lambda p: torch.optim.SGD(p, lr=lr, momentum=0.9),
                 "Adam": lambda p: torch.optim.Adam(p, lr=lr),
                 "AdamW": lambda p: torch.optim.AdamW(p, lr=lr)}[opt_name](net.parameters())
    epochs = params["epochs"]
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, epochs) if params["cos_lr"] else None
    loss_fn = nn.CrossEntropyLoss() if task == "classify" else nn.MSELoss()
    (out / "weights").mkdir(exist_ok=True)
    best_score, best_epoch, stale, epoch = None, 0, 0, 0
    val_split = "val" if "val" in sets else None

    def snapshot():
        return {"state_dict": net.state_dict(), "layers": layers, "input_shape": input_shape, "task": task,
                "classes": classes, "norm": norm, "feature_columns": features, "epoch": epoch}

    if resume:
        saved = checkpoint["training"]
        optimizer.load_state_dict(saved["optimizer"])
        if scheduler:
            scheduler.load_state_dict(saved["scheduler"])
        torch.set_rng_state(saved["rng"])
        if device.type == "cuda" and saved.get("cuda_rng") is not None:  # dropout draws from the GPU's own generator
            torch.cuda.set_rng_state(saved["cuda_rng"], device)
        best_score, best_epoch, stale, epoch = saved["best_score"], saved["best_epoch"], saved["stale"], checkpoint["epoch"]
        log(f"resuming after epoch {epoch} of {epochs}")

    for epoch in range(epoch + 1, epochs + 1):
        net.train()
        total, loss_sum = 0, 0.0
        for xb, yb in loader("train", shuffle=True):
            xb, yb = xb.to(device), yb.to(device)
            optimizer.zero_grad()
            loss = loss_fn(net(xb), yb)
            loss.backward()
            optimizer.step()
            loss_sum += loss.item() * len(xb)
            total += len(xb)
        if scheduler:
            scheduler.step()
        metrics = {"train/loss": loss_sum / max(total, 1), "lr": optimizer.param_groups[0]["lr"]}
        if val_split:
            val, _ = evaluate(net, loader(val_split), task, device, n_classes, y_std)
            metrics.update({f"val/{k}": v for k, v in val.items()})
        reporter.progress(epoch, epochs, clean_metrics(metrics))
        log(" ".join(f"{k}={v:.4g}" for k, v in metrics.items()) + f"  [{epoch}/{epochs}]")
        score = -metrics.get("val/loss", metrics["train/loss"])
        torch.save(snapshot(), out / "weights" / "last.pt")
        if best_score is None or score > best_score:
            best_score, best_epoch, stale = score, epoch, 0
            torch.save(snapshot(), out / "weights" / "best.pt")
        else:
            stale += 1
        training = {"optimizer": optimizer.state_dict(), "scheduler": scheduler.state_dict() if scheduler else None,
                    "rng": torch.get_rng_state(),
                    "cuda_rng": torch.cuda.get_rng_state(device) if device.type == "cuda" else None,
                    "best_score": best_score, "best_epoch": best_epoch, "stale": stale}
        keep_for_resume(out, lambda tmp: torch.save({**snapshot(), "training": training}, tmp))
        if stale and params["patience"] and stale >= params["patience"]:
            log(f"early stop: no improvement for {stale} epochs")
            break
    final = dict(reporter.history[-1]) if reporter.history else {}
    final.pop("epoch", None)
    final["best_epoch"] = best_epoch
    return clean_metrics(final), _torch_summary(task, {k.split("/")[-1]: v for k, v in final.items() if k.startswith("val/")},
                                                f"Trained {epoch} epochs (best {best_epoch})"), []


def _torch_summary(task, metrics, prefix):
    if task == "classify" and "accuracy" in metrics:
        return f"{prefix}: accuracy {metrics['accuracy']:.3f}, loss {metrics['loss']:.4f}"
    if task == "regress" and "rmse" in metrics:
        return f"{prefix}: RMSE {metrics['rmse']:.4g}, MAE {metrics['mae']:.4g}, R² {metrics['r2']:.3f}"
    return prefix


def pytorch_predict(net, cfg, out, device, input_shape, classes, norm, features):
    import torch
    from PIL import Image

    net.eval()
    source = cfg["source"]
    results = []
    if source.lower().endswith(".csv"):
        rows, X = csv_features(source, features, norm)
        with torch.no_grad():
            outputs = net(X.to(device)).cpu()
        target = out / "predictions.csv"
        with open(target, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]) + ["prediction", "confidence"])
            writer.writeheader()
            for row, o in zip(rows, outputs):
                if cfg["task"] == "classify":
                    probs = torch.softmax(o, 0)
                    i = int(probs.argmax())
                    row.update(prediction=classes[i] if classes else i, confidence=round(float(probs[i]), 4))
                else:
                    row.update(prediction=round(float(o[0]) * norm.get("y_std", 1) + norm.get("y_mean", 0), 6),
                               confidence="")
                writer.writerow(row)
        return {"rows": len(rows)}, f"Predicted {len(rows)} rows: predictions.csv", []

    transform = image_transform(input_shape)
    images = [p for p in _prediction_sources(source) if p.suffix.lower() in IMAGE_EXTS]
    if not images:
        raise RuntimeError("No images found at the source.")
    counts = {}
    for image in images:
        with Image.open(image) as im:
            x = transform(im.convert("RGB")).unsqueeze(0).to(device)
        with torch.no_grad():
            o = net(x)[0].cpu()
        if cfg["task"] == "classify":
            probs = torch.softmax(o, 0)
            i = int(probs.argmax())
            name = classes[i] if classes else str(i)
            counts[name] = counts.get(name, 0) + 1
            results.append({"file": os.path.relpath(image, source) if os.path.isdir(source) else image.name,
                            "class": name, "confidence": round(float(probs[i]), 4)})
        else:
            results.append({"file": image.name, "value": round(float(o[0]), 6)})
    write_json(out / "predictions.json", {"counts": counts, "images": results[:MAX_SAVED_PREDICTIONS]})
    metrics = {"images": len(images)}
    metrics.update({f"count/{k}": v for k, v in counts.items()})
    top = ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1])[:6])
    return metrics, f"Predicted {len(images)} images" + (f" ({top})" if top else ""), []


def csv_features(path, features, norm):
    """Rows of a CSV to predict on, scaled like the training data (the target column may be missing)."""
    import torch

    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise RuntimeError("The CSV file has no rows.")
    missing = [c for c in features if c not in rows[0]]
    if missing:
        raise RuntimeError(f"The CSV is missing the training feature columns: {', '.join(missing)}")
    X = torch.tensor([[float(r[c] or 0) for c in features] for r in rows], dtype=torch.float32)
    X = (X - torch.tensor(norm["mean"])) / torch.tensor(norm["std"])
    return rows, X


# ---------------------------------------------------------------------------

def stop_on_sigterm():
    """Turns `docker stop` into a KeyboardInterrupt, so a stopped run still writes its result."""
    main_pid = os.getpid()

    def handler(signum, frame):
        if os.getpid() != main_pid:  # data loader workers inherit the handler
            os._exit(143)
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, handler)


def main(config_path):
    stop_on_sigterm()
    cfg = json.loads(Path(config_path).read_text())
    out = Path(cfg["output_dir"])
    out.mkdir(parents=True, exist_ok=True)
    Path(cfg["models_dir"]).mkdir(parents=True, exist_ok=True)
    reporter = Reporter(out, resume=cfg.get("resume", False))
    log(f"{cfg['kind']} run {cfg['run_id']}: {cfg['framework']} {cfg['task']}, model {cfg['model']}, device {cfg['device']}")
    try:
        if cfg["framework"] == "ultralytics":
            metrics, summary, per_class = run_ultralytics(cfg, out, reporter)
        else:
            metrics, summary, per_class = run_pytorch(cfg, out, reporter)
    except KeyboardInterrupt:
        reporter.finish("cancelled", summary="Cancelled")
        return 143
    except BaseException as e:  # noqa: BLE001 - always leave a result behind
        traceback.print_exc()
        reporter.finish("failed", error=f"{type(e).__name__}: {e}"[-2000:], summary="Failed")
        return 1
    reporter.finish("succeeded", metrics, summary, per_class)
    (out / "resume.pt").unlink(missing_ok=True)
    log(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "config.json"))
