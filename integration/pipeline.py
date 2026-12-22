"""Track a fresh ORION CPU experiment or evaluate an existing research run."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import mlflow
import yaml


def track(root: Path, existing: Path | None = None) -> str:
    with tempfile.TemporaryDirectory() as tmp, mlflow.start_run() as active:
        work = Path(tmp)
        env = dict(os.environ, PYTHONPATH=str(root), OMP_NUM_THREADS="2", CUDA_VISIBLE_DEVICES="")

        def execute(module, *args):
            subprocess.run(  # noqa: S603
                [sys.executable, "-m", module, *args], cwd=work, env=env, check=True
            )

        if existing is None:
            execute("orion.synth_data")
            execute("scripts.train", "--config", root / "configs/baseline.yaml")
            run, = (work / "runs").iterdir()
        else:
            run = existing.resolve()
        execute("scripts.evaluate_run", run)
        manifest = json.loads((run / "manifest.json").read_text())
        revision = manifest.get("git_commit", "unknown")
        if existing is None:
            revision = os.getenv("ORION_REVISION", revision)
            manifest["git_commit"] = revision
            (run / "manifest.json").write_text(json.dumps(manifest, indent=2))
        mlflow.set_tag("orion.revision", revision)
        mlflow.log_param("source", "synthetic_widget" if existing is None else run.name)
        if (run / "config.yaml").exists():
            cfg = yaml.safe_load((run / "config.yaml").read_text())
            mlflow.log_params({k: v for k, v in cfg.get("train", {}).items() if isinstance(v, int | float)})
        mlflow.log_metrics(json.loads((run / "evaluation.json").read_text()))
        for name in ("manifest.json", "config.yaml", "model.pt", "metrics.json", "predictions.csv",
                     "confusion_matrix.png", "evaluation.json", "summary.json", "summary.md"):
            if (run / name).is_file():
                mlflow.log_artifact(str(run / name))
        return active.info.run_id


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--orion", type=Path, default=Path("../orion"))
    parser.add_argument("--run", type=Path)
    args = parser.parse_args()
    mlflow.set_experiment("sentinel-orion-evaluation")
    print("Finished MLflow run", track(args.orion.resolve(), args.run))
