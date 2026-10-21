"""
Planning for ML Studio: checks a model plan before anything runs on a node.

For a custom PyTorch network the layer shapes and parameter counts are worked out
here without torch, so a broken network is caught in the browser instead of minutes
into a container start. For Ultralytics models the sizes come from the published
model tables. Memory estimates are rough on purpose: they are for picking a node
and a batch size, not a guarantee.
"""
import math
import re
from typing import Optional

from app.models import (
    LayerShape, LayerSpec, MLDataset, MLPlan, MLPlanCheck, Node, NodeFit, PYTORCH_TASKS, ULTRALYTICS_TASKS,
)

ULTRALYTICS_MODEL_RE = re.compile(r"^(yolov?\d+)([nsmlx])(?:-(seg|cls|pose|obb))?\.(pt|ya?ml)$")
TASK_SUFFIX = {"detect": None, "segment": "seg", "classify": "cls", "pose": "pose", "obb": "obb"}

# Detection models at 640 px: (million parameters, GFLOPs), from the Ultralytics model tables.
DETECT_SIZES = {
    "yolo26": {"n": (2.4, 5.4), "s": (9.5, 20.7), "m": (20.4, 68.2), "l": (24.8, 86.4), "x": (55.7, 193.9)},
    "yolo11": {"n": (2.6, 6.5), "s": (9.4, 21.5), "m": (20.1, 68.0), "l": (25.3, 86.9), "x": (56.9, 194.9)},
    "yolov8": {"n": (3.2, 8.7), "s": (11.2, 28.6), "m": (25.9, 78.9), "l": (43.7, 165.2), "x": (68.2, 257.8)},
}
# Other heads relative to the detection model of the same size.
TASK_PARAM_FACTOR = {"detect": 1.0, "segment": 1.1, "pose": 1.05, "obb": 1.1, "classify": 0.55}
# Training memory per image at 640 px (GB), on top of ~0.8 GB of CUDA context and weights.
TRAIN_GB_PER_IMAGE = {"n": 0.16, "s": 0.22, "m": 0.38, "l": 0.48, "x": 0.75}

ACTIVATIONS = {"relu", "leakyrelu", "gelu", "silu", "sigmoid", "tanh", "softmax", "dropout"}


def parse_ultralytics_model(name: str) -> Optional[dict]:
    m = ULTRALYTICS_MODEL_RE.match(name)
    if not m:
        return None
    family, size, suffix, ext = m.groups()
    task = next((t for t, s in TASK_SUFFIX.items() if s == suffix), "detect")
    return {"family": family, "size": size, "task": task, "pretrained": ext == "pt"}


def propagate_shapes(layers: list[LayerSpec], input_shape: list[int]) -> tuple[list[LayerShape], list[str]]:
    """Output shape and parameter count of each layer of a sequential network (batch dim left out)."""
    shapes: list[LayerShape] = []
    errors: list[str] = []
    shape = list(input_shape)
    for i, layer in enumerate(layers, start=1):
        params = 0
        t = layer.type
        where = f"Layer {i} ({t})"
        if t == "linear":
            if layer.out_features is None:
                errors.append(f"{where}: set out_features.")
                break
            if len(shape) != 1:
                errors.append(f"{where} needs a flat input but gets {shape}; add a flatten layer before it.")
                break
            params = shape[0] * layer.out_features + layer.out_features
            shape = [layer.out_features]
        elif t == "conv2d":
            if layer.out_channels is None:
                errors.append(f"{where}: set out_channels.")
                break
            if len(shape) != 3:
                errors.append(f"{where} needs a [channels, height, width] input but gets {shape}.")
                break
            c, h, w = shape
            k, s, p = layer.kernel_size, layer.stride, layer.padding
            params = c * layer.out_channels * k * k + layer.out_channels
            shape = [layer.out_channels, (h + 2 * p - k) // s + 1, (w + 2 * p - k) // s + 1]
        elif t in ("maxpool2d", "avgpool2d"):
            if len(shape) != 3:
                errors.append(f"{where} needs a [channels, height, width] input but gets {shape}.")
                break
            c, h, w = shape
            k, s, p = layer.kernel_size, layer.stride, layer.padding
            shape = [c, (h + 2 * p - k) // s + 1, (w + 2 * p - k) // s + 1]
        elif t == "adaptiveavgpool2d":
            if len(shape) != 3:
                errors.append(f"{where} needs a [channels, height, width] input but gets {shape}.")
                break
            shape = [shape[0], layer.output_size, layer.output_size]
        elif t == "flatten":
            shape = [math.prod(shape)]
        elif t == "batchnorm1d":
            if len(shape) not in (1, 2):
                errors.append(f"{where} needs a flat input but gets {shape}; use batchnorm2d after conv layers.")
                break
            params = 2 * shape[0]
        elif t == "batchnorm2d":
            if len(shape) != 3:
                errors.append(f"{where} needs a [channels, height, width] input but gets {shape}.")
                break
            params = 2 * shape[0]
        elif t not in ACTIVATIONS:
            errors.append(f"{where}: unknown layer type.")
            break
        if any(d < 1 for d in shape):
            errors.append(f"{where}: the output shrinks to {shape}. Use a larger input, padding or fewer pooling layers.")
            break
        shapes.append(LayerShape(index=i, type=t, output_shape=shape, params=params))
    return shapes, errors


def _ultralytics_estimates(plan: MLPlan, check: MLPlanCheck) -> Optional[str]:
    info = parse_ultralytics_model(plan.base_model)
    if not info:
        check.warnings.append(
            f"{plan.base_model} is not a standard Ultralytics model name, so size and memory can't be estimated."
        )
        return None
    if info["task"] != plan.task:
        suffix = TASK_SUFFIX[plan.task]
        better = f"{info['family']}{info['size']}{'-' + suffix if suffix else ''}.pt"
        check.errors.append(f"{plan.base_model} is a {info['task']} model but the plan's task is {plan.task}; use {better}.")
    sizes = DETECT_SIZES.get(info["family"], {}).get(info["size"])
    if sizes:
        factor = TASK_PARAM_FACTOR[plan.task]
        check.params = int(sizes[0] * factor * 1e6)
        check.gflops = round(sizes[1] * factor * (plan.params.imgsz / 640) ** 2, 1)
    if not info["pretrained"]:
        check.warnings.append("Training from a .yaml starts from random weights; it needs far more data and epochs than fine-tuning a .pt.")
    scale = (plan.params.imgsz / 640) ** 2
    batch = plan.params.batch if plan.params.batch > 0 else 16
    per_image = TRAIN_GB_PER_IMAGE[info["size"]]
    if plan.task == "classify":
        per_image *= 0.25  # 224 px crops, no detection head
    check.est_train_vram_gb = round(0.8 + batch * per_image * scale, 1)
    check.est_infer_vram_gb = round(0.5 + per_image * 0.5 * scale, 1)
    if plan.params.batch == -1:
        check.warnings.append("Batch -1 lets Ultralytics pick the batch for ~60% of GPU memory; the estimate assumes 16.")
    return info["size"]


def _pytorch_estimates(plan: MLPlan, dataset: Optional[MLDataset], check: MLPlanCheck) -> None:
    if not plan.layers:
        check.errors.append("Add at least one layer to the network.")
        return
    if not plan.input_shape or any(d < 1 for d in plan.input_shape):
        check.errors.append("Set the input shape, e.g. 3, 64, 64 for colour images or the number of CSV feature columns.")
        return
    if dataset and dataset.format == "imagefolder" and len(plan.input_shape) != 3:
        check.errors.append("Image datasets need a [channels, height, width] input shape, e.g. 3, 64, 64.")
    if dataset and dataset.format == "csv" and len(plan.input_shape) != 1:
        check.errors.append("CSV datasets need a one-number input shape: the number of feature columns.")
    shapes, errors = propagate_shapes(plan.layers, plan.input_shape)
    check.layers = shapes
    check.errors += errors
    if errors or not shapes:
        return
    check.params = sum(s.params for s in shapes)
    out = shapes[-1].output_shape
    classes = dataset.inspection.classes if dataset and dataset.inspection else []
    if plan.task == "classify":
        if len(out) != 1:
            check.errors.append(f"The network ends with shape {out}; a classifier must end with a linear layer (one output per class).")
        elif classes and out[0] != len(classes):
            check.errors.append(f"The last layer has {out[0]} outputs but the dataset has {len(classes)} classes.")
        if plan.layers[-1].type == "softmax":
            check.warnings.append("Drop the final softmax: training uses cross-entropy loss, which applies it already.")
    elif plan.task == "regress" and out != [1]:
        check.errors.append(f"A regression network must end with one output, but it ends with {out}.")
    batch = max(plan.params.batch, 1)
    activations = sum(math.prod(s.output_shape) for s in shapes) + math.prod(plan.input_shape)
    # weights + gradients + two Adam moments, and activations kept for the backward pass
    train_bytes = check.params * 4 * 4 + batch * activations * 4 * 3
    check.est_train_vram_gb = round(0.4 + train_bytes / 1e9, 2)
    check.est_infer_vram_gb = round(0.3 + (check.params * 4 + batch * activations * 4) / 1e9, 2)


def check_plan(plan: MLPlan, dataset: Optional[MLDataset], nodes: list[Node]) -> MLPlanCheck:
    check = MLPlanCheck(ok=True)
    size = None
    if plan.framework == "ultralytics":
        if plan.task not in ULTRALYTICS_TASKS:
            check.errors.append(f"Ultralytics models don't do {plan.task}; pick detect, segment, classify, pose or obb.")
        else:
            size = _ultralytics_estimates(plan, check)
    else:
        if plan.task not in PYTORCH_TASKS:
            check.errors.append("Custom networks support classify and regress; use an Ultralytics model for detection.")
        else:
            _pytorch_estimates(plan, dataset, check)

    if dataset:
        _check_dataset(plan, dataset, check)
    elif plan.dataset_id:
        check.errors.append("The plan's dataset no longer exists.")
    else:
        check.warnings.append("No dataset chosen yet; you need one to train, validate or test.")

    check.node_fits = rank_nodes(plan, dataset, nodes, check.est_train_vram_gb, size)
    best = next((f for f in check.node_fits if f.fits), None)
    check.recommended_node_id = best.node_id if best else None
    check.ok = not check.errors
    return check


def _check_dataset(plan: MLPlan, dataset: MLDataset, check: MLPlanCheck) -> None:
    wanted = {
        "detect": "yolo", "segment": "yolo", "pose": "yolo", "obb": "yolo",
        "classify": "imagefolder", "regress": "csv",
    }[plan.task]
    if plan.framework == "pytorch" and plan.task == "classify" and dataset.format == "csv":
        wanted = "csv"  # tabular classification
    if dataset.format != wanted:
        check.errors.append(f"Task {plan.task} needs a {wanted} dataset, but {dataset.name} is {dataset.format}.")
    if dataset.format == "csv" and not dataset.target_column:
        check.errors.append(f"Set the target column of {dataset.name}.")
    inspection = dataset.inspection
    if not inspection:
        check.warnings.append(f"{dataset.name} hasn't been inspected yet; use Inspect to check it on the node.")
    elif not inspection.ok:
        check.errors.append(f"{dataset.name}: {inspection.message}")
    elif dataset.format != "csv" and not inspection.splits.get("val") and plan.framework == "ultralytics":
        check.warnings.append(f"{dataset.name} has no val split; Ultralytics validates on it after every epoch.")


def rank_nodes(plan: MLPlan, dataset: Optional[MLDataset], nodes: list[Node],
               train_vram: Optional[float], size: Optional[str]) -> list[NodeFit]:
    fits = []
    for node in nodes:
        reasons = []
        score = 0.0
        cuda = node.gpu_vendor == "nvidia" and node.gpu_count > 0
        fits_node = True
        if cuda:
            score = 100 + node.gpu_vram_gb * node.gpu_count
            if train_vram and node.gpu_vram_gb and train_vram > node.gpu_vram_gb * 0.9:
                score -= 60
                reasons.append(f"needs ~{train_vram} GB but the GPU has {node.gpu_vram_gb} GB; lower the batch or image size")
            else:
                reasons.append(f"{node.gpu_count}x {node.gpu_info or 'NVIDIA GPU'}")
        else:
            score = 10 + node.cpu_cores / 2
            if node.gpu_vendor in ("amd", "intel"):
                reasons.append(f"{node.gpu_vendor.upper()} GPU isn't used by the training images yet, so this runs on CPU")
            else:
                reasons.append(f"CPU only ({node.cpu_cores} cores)")
            if plan.framework == "ultralytics" and size in ("m", "l", "x"):
                score -= 5
                reasons.append("a medium or larger YOLO model trains very slowly on CPU")
        if node.os_type == "windows_wsl":
            score -= 5
        if node.status in ("offline", "error"):
            score -= 80
            fits_node = False
            reasons.append(f"node is {node.status}")
        if dataset and dataset.node_id != node.id:
            score -= 200
            fits_node = False
            reasons.append("the dataset is on another node")
        fits.append(NodeFit(
            node_id=node.id, node_name=node.name, device="cuda" if cuda else "cpu",
            gpu=node.gpu_info if cuda else "", vram_gb=node.gpu_vram_gb if cuda else 0,
            fits=fits_node, score=round(score, 1), reason="; ".join(reasons),
        ))
    fits.sort(key=lambda f: f.score, reverse=True)
    return fits
