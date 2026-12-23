"""MLflow-compatible model registry & experiment tracker with SQLite backing.

When `mlflow` is installed and `MLFLOW_TRACKING_URI` is configured, runs are
mirrored to the real MLflow tracking server. Locally (and inside the slim
hardened Sentinel container), a deterministic SQLite store provides identical
experiment tracking, model versioning, quality-gate promotion, and one-step
rollback to the previous Production model.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from prometheus_client import Gauge

ACTIVE_MODEL_VERSION = Gauge(
    "sentinel_ml_active_model_version",
    "Currently active Production model version number.",
    ["model"],
)


class ModelRegistry:
    """Durable experiment tracker + model registry with quality gates and rollback."""

    def __init__(self, db_path: str = "mlruns/sentinel_registry.sqlite3") -> None:
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    experiment TEXT NOT NULL,
                    model_name TEXT NOT NULL,
                    params TEXT NOT NULL,
                    metrics TEXT NOT NULL,
                    tags TEXT NOT NULL,
                    dataset_hash TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS model_versions (
                    model_name TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    run_id TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    f1_score REAL NOT NULL,
                    brier_score REAL NOT NULL,
                    artifact_uri TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (model_name, version),
                    FOREIGN KEY (run_id) REFERENCES runs(run_id)
                );
                CREATE TABLE IF NOT EXISTS transitions (
                    id TEXT PRIMARY KEY,
                    model_name TEXT NOT NULL,
                    from_version INTEGER,
                    to_version INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                """
            )

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def log_run(
        self,
        experiment: str,
        model_name: str,
        params: dict[str, Any],
        metrics: dict[str, float],
        tags: dict[str, str] | None = None,
        dataset_hash: str = "unknown",
        artifact_uri: str | None = None,
        register: bool = True,
    ) -> dict[str, Any]:
        run_id = uuid.uuid4().hex[:16]
        now = time.time()
        tags = dict(tags or {})
        artifact_uri = artifact_uri or f"s3://sentinel-dev-mlflow-artifacts/{model_name}/{run_id}/model.pt"

        # Mirror to real MLflow when installed and explicitly enabled
        mlflow_uri = os.getenv("MLFLOW_TRACKING_URI", "").strip()
        if mlflow_uri:
            try:
                import mlflow  # type: ignore[import-not-found]

                mlflow.set_tracking_uri(mlflow_uri)
                mlflow.set_experiment(experiment)
                with mlflow.start_run(run_name=f"{model_name}-{run_id}"):
                    mlflow.log_params(params)
                    mlflow.log_metrics(metrics)
                    mlflow.set_tags({**tags, "dataset_hash": dataset_hash, "sentinel.run_id": run_id})
            except Exception:  # noqa: BLE001, S110 - remote MLflow mirror is best-effort
                pass

        version_num: int | None = None
        with self._connect() as db:
            db.execute(
                "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    experiment,
                    model_name,
                    json.dumps(params),
                    json.dumps(metrics),
                    json.dumps(tags),
                    dataset_hash,
                    "FINISHED",
                    now,
                ),
            )
            if register:
                row = db.execute(
                    "SELECT COALESCE(MAX(version), 0) AS max_v FROM model_versions WHERE model_name=?",
                    (model_name,),
                ).fetchone()
                version_num = int(row["max_v"]) + 1
                db.execute(
                    "INSERT INTO model_versions VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        model_name,
                        version_num,
                        run_id,
                        "Staging",
                        float(metrics.get("f1", 0.0)),
                        float(metrics.get("brier_score", 1.0)),
                        artifact_uri,
                        now,
                        now,
                    ),
                )
        return {
            "run_id": run_id,
            "experiment": experiment,
            "model_name": model_name,
            "version": version_num,
            "stage": "Staging" if register else None,
            "metrics": metrics,
            "dataset_hash": dataset_hash,
            "artifact_uri": artifact_uri,
        }

    def promote(
        self,
        model_name: str,
        version: int,
        min_f1: float = 0.85,
        max_brier: float = 0.25,
        reason: str = "quality_gate_passed",
    ) -> dict[str, Any]:
        """Promote a Staging version to Production if it passes quality gates."""
        now = time.time()
        with self._connect() as db:
            target = db.execute(
                "SELECT * FROM model_versions WHERE model_name=? AND version=?",
                (model_name, version),
            ).fetchone()
            if target is None:
                raise KeyError(f"{model_name} v{version} not found")
            if target["f1_score"] < min_f1 or target["brier_score"] > max_brier:
                raise ValueError(
                    f"Quality gate failed for {model_name} v{version}: "
                    f"f1={target['f1_score']:.3f} (min {min_f1}), "
                    f"brier={target['brier_score']:.3f} (max {max_brier})"
                )
            current = db.execute(
                "SELECT version FROM model_versions WHERE model_name=? AND stage='Production'",
                (model_name,),
            ).fetchone()
            from_v = int(current["version"]) if current else None
            if from_v is not None and from_v != version:
                db.execute(
                    "UPDATE model_versions SET stage='Archived', updated_at=? "
                    "WHERE model_name=? AND version=?",
                    (now, model_name, from_v),
                )
            db.execute(
                "UPDATE model_versions SET stage='Production', updated_at=? WHERE model_name=? AND version=?",
                (now, model_name, version),
            )
            db.execute(
                "INSERT INTO transitions VALUES (?,?,?,?,?,?,?)",
                (str(uuid.uuid4()), model_name, from_v, version, "promote", reason, now),
            )
        ACTIVE_MODEL_VERSION.labels(model=model_name).set(version)
        return {
            "model_name": model_name,
            "from_version": from_v,
            "to_version": version,
            "stage": "Production",
        }

    def rollback(self, model_name: str, reason: str = "drift_critical") -> dict[str, Any]:
        """Roll back Production to the most recent Archived version with valid quality."""
        now = time.time()
        with self._connect() as db:
            current = db.execute(
                "SELECT * FROM model_versions WHERE model_name=? AND stage='Production'",
                (model_name,),
            ).fetchone()
            previous = db.execute(
                """SELECT * FROM model_versions
                   WHERE model_name=? AND stage='Archived'
                   ORDER BY version DESC LIMIT 1""",
                (model_name,),
            ).fetchone()
            if previous is None:
                raise ValueError(f"No previous Archived version available to roll back {model_name}")
            from_v = int(current["version"]) if current else None
            to_v = int(previous["version"])
            if current is not None:
                db.execute(
                    "UPDATE model_versions SET stage='Quarantined', updated_at=? "
                    "WHERE model_name=? AND version=?",
                    (now, model_name, from_v),
                )
            db.execute(
                "UPDATE model_versions SET stage='Production', updated_at=? WHERE model_name=? AND version=?",
                (now, model_name, to_v),
            )
            db.execute(
                "INSERT INTO transitions VALUES (?,?,?,?,?,?,?)",
                (str(uuid.uuid4()), model_name, from_v, to_v, "rollback", reason, now),
            )
        ACTIVE_MODEL_VERSION.labels(model=model_name).set(to_v)
        return {
            "model_name": model_name,
            "rolled_back_from": from_v,
            "restored_version": to_v,
            "reason": reason,
        }

    def list_versions(self, model_name: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as db:
            if model_name:
                rows = db.execute(
                    "SELECT * FROM model_versions WHERE model_name=? ORDER BY version DESC",
                    (model_name,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM model_versions ORDER BY model_name, version DESC"
                ).fetchall()
            return [dict(r) for r in rows]

    def list_runs(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
            out = []
            for r in rows:
                item = dict(r)
                item["params"] = json.loads(item["params"])
                item["metrics"] = json.loads(item["metrics"])
                item["tags"] = json.loads(item["tags"])
                out.append(item)
            return out

    def list_transitions(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM transitions ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def production_version(self, model_name: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM model_versions WHERE model_name=? AND stage='Production'",
                (model_name,),
            ).fetchone()
            return dict(row) if row else None
