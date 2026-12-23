"""Structural validation of YAML, JSON, Helm, Prometheus, Grafana, DVC, and Terraform configs."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_yaml_configs_are_valid():
    yaml_files = [
        "dvc.yaml",
        "params.yaml",
        "docker-compose.yml",
        "compose.ops.yml",
        "compose.mlops.yml",
        "prometheus/prometheus.yml",
        "prometheus/alerts.yml",
        "prometheus/ops-alerts.yml",
        "prometheus/mlops-alerts.yml",
        "deploy/helm/sentinel-llm/Chart.yaml",
        "deploy/helm/sentinel-llm/values.yaml",
        "deploy/helm/sentinel-llm/values-dev.yaml",
        "deploy/helm/sentinel-llm/values-prod.yaml",
        "deploy/argocd/apps/sentinel-llm.yaml",
        "deploy/argocd/projects/sentinel.yaml",
    ]
    for rel in yaml_files:
        data = yaml.safe_load((ROOT / rel).read_text(encoding="utf-8"))
        assert isinstance(data, dict), f"{rel} did not parse to a YAML mapping"


def test_grafana_dashboard_and_prometheus_rules_alignment():
    prom = yaml.safe_load((ROOT / "prometheus/prometheus.yml").read_text(encoding="utf-8"))
    assert "/etc/prometheus/mlops-alerts.yml" in prom["rule_files"]

    alerts = yaml.safe_load((ROOT / "prometheus/mlops-alerts.yml").read_text(encoding="utf-8"))
    alert_names = {r["alert"] for g in alerts["groups"] for r in g["rules"]}
    assert {
        "SentinelModelDriftCritical",
        "SentinelGPUKVCacheSaturated",
        "SentinelGPUIdleWaste",
        "SentinelFinOpsBudgetWarning",
    }.issubset(alert_names)

    dash = json.loads((ROOT / "grafana/dashboards/sentinel-mlops-finops.json").read_text(encoding="utf-8"))
    assert dash["uid"] == "sentinel-mlops-finops"
    assert len(dash["panels"]) >= 8


def test_terraform_finops_module_structure_and_wiring():
    mod_dir = ROOT / "infra/terraform/modules/finops-budgets"
    for fname in ("main.tf", "variables.tf", "outputs.tf", "versions.tf", "tests/finops_budgets.tftest.hcl"):
        content = (mod_dir / fname).read_text(encoding="utf-8")
        assert content.count("{") == content.count("}"), f"Unbalanced braces in {fname}"

    main_tf = (mod_dir / "main.tf").read_text(encoding="utf-8")
    assert "kms_master_key_id = var.kms_key_arn" in main_tf
    assert "aws_budgets_budget" in main_tf
    assert "aws_ce_anomaly_monitor" in main_tf

    platform_tf = (ROOT / "infra/terraform/stacks/platform/main.tf").read_text(encoding="utf-8")
    assert 'module "finops_budgets"' in platform_tf
