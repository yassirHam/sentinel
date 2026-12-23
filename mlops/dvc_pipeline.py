"""Reproducible DVC-aligned MLOps pipeline stages (prepare -> train -> evaluate -> drift).

Designed to run via `dvc repro` OR directly via `python -m mlops.dvc_pipeline run`
with deterministic seeds, SHA-256 dataset fingerprinting, MLflow registry logging,
and statistical drift verification.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
from pathlib import Path
from typing import Any

from .drift import DriftDetector
from .mlflow_registry import ModelRegistry

DEFAULT_PARAMS: dict[str, Any] = {
    "dataset": {"seed": 42, "n_samples": 600, "defect_ratio": 0.20, "noise": 0.04},
    "train": {"epochs": 12, "learning_rate": 0.05, "l2_reg": 0.001, "threshold": 0.50},
    "quality_gates": {"min_f1": 0.85, "max_brier": 0.25},
    "drift": {"psi_warn": 0.10, "psi_critical": 0.25, "simulate_shift": 0.0},
}


def _parse_simple_yaml(text: str) -> dict[str, Any]:
    """Minimal stdlib parser for 2-level key/value YAML files like params.yaml."""
    stripped = text.strip()
    if stripped.startswith("{"):
        return json.loads(stripped)
    out: dict[str, Any] = {}
    section: str | None = None
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        if not line.startswith((" ", "\t")) and line.endswith(":"):
            section = line[:-1].strip()
            out[section] = {}
        elif ":" in line and section is not None:
            k, v = line.split(":", 1)
            val_s = v.strip().strip("\"'")
            if val_s.lower() in ("true", "false"):
                val: Any = val_s.lower() == "true"
            else:
                try:
                    val = int(val_s) if val_s.isdigit() else float(val_s)
                except ValueError:
                    val = val_s
            out[section][k.strip()] = val
    return out


def load_params(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return json.loads(json.dumps(DEFAULT_PARAMS))
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore[import-untyped]

        loaded = yaml.safe_load(text) or {}
    except ImportError:
        loaded = _parse_simple_yaml(text)
    merged = json.loads(json.dumps(DEFAULT_PARAMS))
    for section, values in loaded.items():
        if isinstance(values, dict) and section in merged:
            merged[section].update(values)
    return merged


def _sigmoid(x: float) -> float:
    x = max(-30.0, min(30.0, x))
    return 1.0 / (1.0 + math.exp(-x))


def stage_prepare(params: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    """Generate a versioned, SHA-256 fingerprinted synthetic widget dataset."""
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg = params["dataset"]
    rng = random.Random(int(cfg["seed"]))  # noqa: S311 - deterministic ML dataset seed
    n = int(cfg["n_samples"])
    defect_ratio = float(cfg["defect_ratio"])
    noise = float(cfg["noise"])

    rows = []
    for idx in range(n):
        is_defect = 1 if rng.random() < defect_ratio else 0
        # Distinct feature signatures for normal vs defective widgets
        brightness = round(rng.gauss(0.50 if not is_defect else 0.34, 0.05 + noise), 5)
        contrast = round(rng.gauss(0.18 if not is_defect else 0.31, 0.03 + noise * 0.5), 5)
        edge_density = round(rng.gauss(0.12 if not is_defect else 0.26, 0.02 + noise * 0.5), 5)
        embedding_norm = round(rng.gauss(1.00 if not is_defect else 1.24, 0.05 + noise), 5)
        rows.append(
            {
                "id": idx,
                "brightness_mean": brightness,
                "contrast_std": contrast,
                "edge_density": edge_density,
                "embedding_norm": embedding_norm,
                "label": is_defect,
            }
        )

    split = int(n * 0.75)
    dataset = {"train": rows[:split], "test": rows[split:]}
    payload = json.dumps(dataset, sort_keys=True).encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()
    (out_dir / "dataset.json").write_bytes(payload)
    meta = {
        "dataset_hash": digest,
        "train_count": len(dataset["train"]),
        "test_count": len(dataset["test"]),
        "seed": cfg["seed"],
    }
    (out_dir / "dataset_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def stage_train(params: dict[str, Any], data_dir: Path, model_dir: Path) -> dict[str, Any]:
    """Train a lightweight logistic defect classifier (zero external ML deps)."""
    model_dir.mkdir(parents=True, exist_ok=True)
    dataset = json.loads((data_dir / "dataset.json").read_text(encoding="utf-8"))
    train_rows = dataset["train"]
    features = ("brightness_mean", "contrast_std", "edge_density", "embedding_norm")
    cfg = params["train"]
    epochs = int(cfg["epochs"])
    lr = float(cfg["learning_rate"])
    l2 = float(cfg["l2_reg"])

    weights = [0.0] * len(features)
    bias = 0.0
    # Z-score standardize features on training split for stable convergence
    means = [sum(row[f] for row in train_rows) / max(1, len(train_rows)) for f in features]
    stds = [
        max(
            1e-6,
            math.sqrt(
                sum((row[f] - means[k]) ** 2 for row in train_rows) / max(1, len(train_rows))
            ),
        )
        for k, f in enumerate(features)
    ]
    pos_count = sum(1 for row in train_rows if row["label"] == 1)
    pos_weight = (len(train_rows) - pos_count) / max(1, pos_count)

    for _ in range(epochs):
        grad_w = [0.0] * len(features)
        grad_b = 0.0
        for row in train_rows:
            x = [(row[f] - means[k]) / stds[k] for k, f in enumerate(features)]
            y = float(row["label"])
            pred = _sigmoid(sum(w * xi for w, xi in zip(weights, x, strict=True)) + bias)
            sample_w = pos_weight if y == 1.0 else 1.0
            err = (pred - y) * sample_w
            for k in range(len(features)):
                grad_w[k] += err * x[k]
            grad_b += err
        m = max(1, len(train_rows))
        for k in range(len(features)):
            weights[k] -= lr * ((grad_w[k] / m) + l2 * weights[k])
        bias -= lr * (grad_b / m)

    artifact = {
        "model_name": "orion-defect-detector",
        "features": list(features),
        "means": [round(mu, 6) for mu in means],
        "stds": [round(sd, 6) for sd in stds],
        "weights": [round(w, 6) for w in weights],
        "bias": round(bias, 6),
        "threshold": float(cfg["threshold"]),
    }
    (model_dir / "model.json").write_text(json.dumps(artifact, indent=2), encoding="utf-8")
    return artifact


def stage_evaluate(
    params: dict[str, Any],
    data_dir: Path,
    model_dir: Path,
    registry_db: str = "mlruns/sentinel_registry.sqlite3",
) -> dict[str, Any]:
    """Evaluate held-out split, compute F1/Brier, and log/promote in MLflow registry."""
    dataset = json.loads((data_dir / "dataset.json").read_text(encoding="utf-8"))
    meta = json.loads((data_dir / "dataset_meta.json").read_text(encoding="utf-8"))
    artifact = json.loads((model_dir / "model.json").read_text(encoding="utf-8"))
    features = artifact["features"]
    means = artifact["means"]
    stds = artifact["stds"]
    weights = artifact["weights"]
    bias = artifact["bias"]
    threshold = artifact["threshold"]

    tp = fp = fn = tn = 0
    brier_sum = 0.0
    for row in dataset["test"]:
        x = [(row[f] - means[k]) / stds[k] for k, f in enumerate(features)]
        y = int(row["label"])
        prob = _sigmoid(sum(w * xi for w, xi in zip(weights, x, strict=True)) + bias)
        pred = 1 if prob >= threshold else 0
        brier_sum += (prob - y) ** 2
        if pred == 1 and y == 1:
            tp += 1
        elif pred == 1 and y == 0:
            fp += 1
        elif pred == 0 and y == 1:
            fn += 1
        else:
            tn += 1

    total = max(1, tp + fp + fn + tn)
    precision = tp / max(1, tp + fp)
    recall = tp / max(1, tp + fn)
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    accuracy = (tp + tn) / total
    brier = brier_sum / total

    metrics = {
        "accuracy": round(accuracy, 4),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "brier_score": round(brier, 4),
    }
    (model_dir / "dvc_metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    registry = ModelRegistry(registry_db)
    run = registry.log_run(
        experiment="sentinel-dvc-mlops",
        model_name=artifact["model_name"],
        params={**params["dataset"], **params["train"]},
        metrics=metrics,
        tags={"pipeline": "dvc", "axis": "jalal-mlops"},
        dataset_hash=meta["dataset_hash"],
        artifact_uri=str((model_dir / "model.json").resolve()),
    )
    gates = params["quality_gates"]
    promoted = False
    if metrics["f1"] >= gates["min_f1"] and metrics["brier_score"] <= gates["max_brier"]:
        registry.promote(artifact["model_name"], run["version"], gates["min_f1"], gates["max_brier"])
        promoted = True
    return {"metrics": metrics, "run": run, "promoted": promoted}


def stage_drift(params: dict[str, Any], data_dir: Path, model_dir: Path) -> dict[str, Any]:
    """Compare production window against training reference and write drift_report.json."""
    dataset = json.loads((data_dir / "dataset.json").read_text(encoding="utf-8"))
    features = ("brightness_mean", "contrast_std", "edge_density", "embedding_norm")
    ref = {f: [row[f] for row in dataset["train"]] for f in features}
    shift = float(params["drift"].get("simulate_shift", 0.0))
    cur = {f: [round(row[f] + shift, 5) for row in dataset["test"]] for f in features}

    detector = DriftDetector(
        model_name="orion-defect-detector",
        psi_warn=float(params["drift"]["psi_warn"]),
        psi_critical=float(params["drift"]["psi_critical"]),
    )
    detector.set_reference(ref)
    report = detector.evaluate(cur)
    result = report.to_dict()
    (model_dir / "drift_report.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def run_all(
    params_path: Path = Path("params.yaml"),
    work_dir: Path = Path("mlops_artifacts"),
    registry_db: str = "mlruns/sentinel_registry.sqlite3",
) -> dict[str, Any]:
    params = load_params(params_path)
    data_dir = work_dir / "data"
    model_dir = work_dir / "models"
    prep = stage_prepare(params, data_dir)
    train = stage_train(params, data_dir, model_dir)
    ev = stage_evaluate(params, data_dir, model_dir, registry_db=registry_db)
    drift = stage_drift(params, data_dir, model_dir)
    return {"prepare": prep, "train": train, "evaluate": ev, "drift": drift}


def main() -> None:  # pragma: no cover
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["prepare", "train", "evaluate", "drift", "run"])
    parser.add_argument("--params", type=Path, default=Path("params.yaml"))
    parser.add_argument("--work-dir", type=Path, default=Path("mlops_artifacts"))
    parser.add_argument("--registry-db", default="mlruns/sentinel_registry.sqlite3")
    args = parser.parse_args()
    params = load_params(args.params)
    data_dir = args.work_dir / "data"
    model_dir = args.work_dir / "models"
    if args.stage == "prepare":
        out = stage_prepare(params, data_dir)
    elif args.stage == "train":
        out = stage_train(params, data_dir, model_dir)
    elif args.stage == "evaluate":
        out = stage_evaluate(params, data_dir, model_dir, registry_db=args.registry_db)
    elif args.stage == "drift":
        out = stage_drift(params, data_dir, model_dir)
    else:
        out = run_all(args.params, args.work_dir, args.registry_db)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":  # pragma: no cover
    main()
