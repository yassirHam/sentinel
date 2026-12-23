"""Amine's isolated kind/Kyverno/Argo CD rotation and guarded rollback lab.

Uses kind-sentinel-amine only. Git pushes stay inside the disposable in-cluster
Gitea fixture. Never pushes GitHub, touches AWS or alters a user's other cluster.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import gitops_local
from observability_test import wait_for

ROOT = Path(__file__).resolve().parents[1]
CTX, CLUSTER = "kind-sentinel-amine", "sentinel-amine"
os.environ["PATH"] = str(ROOT / ".tools/bin") + os.pathsep + os.environ.get("PATH", "")
os.environ["GIT_TERMINAL_PROMPT"] = "0"
REMOTE = "http://git.gitops.svc.cluster.local:3000/sentinel/sentinel-orion.git"


def run(argv, check=True, input_text=None, cwd=ROOT, timeout=720):
    result = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                            input=input_text, cwd=cwd, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError("Command failed: " + argv[0] + "\n" + result.stdout[-2000:] + result.stderr[-2000:])
    return result


def k(*args, **kwargs):
    check = kwargs.pop("check", True)
    for _attempt in range(12):
        result = run(["kubectl", "--context", CTX, *args], check=False, **kwargs)
        transient = any(message in result.stderr for message in (
            "Unable to connect", "TLS handshake timeout", "unexpected EOF", "server: EOF",
            "context deadline exceeded", "connection reset", "connection refused",
        ))
        if result.returncode == 0 or not transient:
            break
        time.sleep(5)
    if check and result.returncode:
        raise RuntimeError("kubectl failed: " + result.stdout[-1000:] + result.stderr[-2000:])
    return result


def apply(doc):
    return k("apply", "-f", "-", input_text=json.dumps(doc))


def namespace(name):
    apply({"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": name, "labels": {
        "sentinel.io/env": "dev", "pod-security.kubernetes.io/enforce": "restricted",
    }}})


def load_images():
    run(["docker", "tag", "sentinel-sample-service:0.1.0", "sentinel-sample-service:amine"])
    run(["docker", "tag", "redis:7.4.7-alpine", "sentinel-redis:7.4.7"])
    for image, filename in [("sentinel-sample-service:amine", "sentinel-api-amd64.tar"),
                            ("sentinel-redis:7.4.7", "sentinel-redis-amd64.tar")]:
        archive = ROOT / ".tools" / filename
        run(["docker", "image", "save", "--platform", "linux/amd64", "-o", str(archive), image])
        run(["kind", "load", "image-archive", str(archive), "--name", CLUSTER])


def bootstrap():
    if CLUSTER not in run(["kind", "get", "clusters"]).stdout.split():
        run(["kind", "create", "cluster", "--name", CLUSTER, "--image",
             "kindest/node:v1.36.4@sha256:099e049362a1526b2db71494e1947aae99bd16290d7c895f2b7ea312e3cbfaed",
             "--wait", "180s"])
    for repo, url in [("kyverno", "https://kyverno.github.io/kyverno/"),
                      ("argo", "https://argoproj.github.io/argo-helm")]:
        run(["helm", "repo", "add", repo, url, "--force-update"])
    run(["helm", "repo", "update", "kyverno", "argo"])
    for name, chart, version in [("kyverno", "kyverno/kyverno", "3.9.2"),
                                 ("argocd", "argo/argo-cd", "10.11.6")]:
        print("Installing/verifying " + name, flush=True)
        run(["helm", "upgrade", "--install", name, chart, "--kube-context", CTX, "-n", name,
             "--create-namespace", "--version", version, "-f", f"deploy/platform/{name}-values.yaml",
             "--wait=legacy", "--timeout", "600s"])
    k("apply", "-f", str(ROOT / "deploy/policies/kyverno"))
    k("apply", "-f", str(ROOT / "deploy/argocd/projects"))
    k("apply", "-f", str(ROOT / "deploy/kind/gitea.yaml"))
    k("rollout", "status", "deployment/git", "-n", "gitops", "--timeout=300s")
    namespace("sentinel-ops")
    secret = k("create", "secret", "generic", "sentinel-ops-auth", "-n", "sentinel-ops",
               "--from-file=token=" + str(ROOT / ".secrets/sentinel_ops_token"), "--dry-run=client", "-o", "json")
    k("apply", "-f", "-", input_text=secret.stdout)
    load_images()
    print("Platform ready: " + CTX, flush=True)


def good_pod(name, namespace_name="sentinel-ops"):
    return {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": name, "namespace": namespace_name},
            "spec": {"automountServiceAccountToken": False,
                     "securityContext": {"runAsNonRoot": True, "runAsUser": 10001,
                                         "seccompProfile": {"type": "RuntimeDefault"}},
                     "containers": [{"name": "api", "image": "sentinel-sample-service:amine",
                                     "imagePullPolicy": "Never",
                                     "securityContext": {"allowPrivilegeEscalation": False,
                                                         "readOnlyRootFilesystem": True,
                                                         "capabilities": {"drop": ["ALL"]}},
                                     "resources": {"requests": {"cpu": "50m", "memory": "96Mi"},
                                                   "limits": {"memory": "256Mi"}},
                                     "ports": [{"name": "http", "containerPort": 8000}],
                                     "livenessProbe": {"httpGet": {"path": "/healthz", "port": "http"}},
                                     "readinessProbe": {"httpGet": {"path": "/readyz", "port": "http"}}}]}}


def test():
    evidence = {"started_at": dt.datetime.now(dt.UTC).isoformat(), "context": CTX, "checks": {}}
    output = ROOT / "docs/evidence/amine/platform.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    forward = None

    def record(name, value=True):
        evidence["checks"][name] = value
        print("PASS " + name, flush=True)

    def deployment():
        return json.loads(k("get", "deploy", "sentinel-ops", "-n", "sentinel-ops", "-o", "json").stdout)

    def app_status():
        return json.loads(k("get", "applications.argoproj.io", "sentinel-ops", "-n", "argocd", "-o", "json").stdout)

    def synced():
        app = app_status()
        return (app.get("status", {}).get("sync", {}).get("status") == "Synced"
                and app.get("status", {}).get("health", {}).get("status") == "Healthy")

    def log_level():
        return next(item["value"] for item in deployment()["spec"]["template"]["spec"]["containers"][0]["env"]
                    if item["name"] == "LOG_LEVEL")

    def refresh():
        k("annotate", "applications.argoproj.io", "sentinel-ops", "-n", "argocd",
          "argocd.argoproj.io/refresh=hard", "--overwrite")

    try:
        nodes = json.loads(k("get", "nodes", "-o", "json").stdout)["items"]
        assert nodes and all(any(c["type"] == "Ready" and c["status"] == "True"
                                 for c in node["status"]["conditions"]) for node in nodes)
        record("kubernetes_ready", [{"name": node["metadata"]["name"],
                                     "version": node["status"]["nodeInfo"]["kubeletVersion"]} for node in nodes])
        outcomes = []
        cases = [("secret-reference", {"name": "OPS_API_TOKEN", "valueFrom": {
            "secretKeyRef": {"name": "sentinel-ops-auth", "key": "token"}}}, True, False),
                 ("workload-identity", {"name": "LOG_LEVEL", "value": "INFO"}, True, False),
                 ("literal-token", {"name": "SENTINEL_OPS_TOKEN", "value": "fixture-only"}, False, False),
                 ("literal-cloud", {"name": "AWS_SECRET_ACCESS_KEY", "value": "fixture-only"}, False, False),
                 ("init-cloud", {"name": "AWS_ACCESS_KEY_ID", "value": "fixture-only"}, False, True)]
        for name, env, allowed, init in cases:
            pod = good_pod(name)
            if init:
                pod["spec"]["initContainers"] = [copy.deepcopy(pod["spec"]["containers"][0])]
                pod["spec"]["initContainers"][0]["env"] = [env]
                pod["spec"]["initContainers"][0]["name"] = "init"
                for field in ("livenessProbe", "readinessProbe", "ports"):
                    pod["spec"]["initContainers"][0].pop(field, None)
                pod["spec"]["initContainers"][0]["command"] = ["true"]
            else:
                pod["spec"]["containers"][0]["env"] = [env]
            result = k("apply", "--dry-run=server", "-f", "-", input_text=json.dumps(pod), check=False)
            assert (result.returncode == 0) == allowed, name + ": " + result.stderr
            if not allowed:
                assert "sentinel-no-plaintext-credentials" in result.stderr, name + ": " + result.stderr
            outcomes.append({"case": name, "admitted": allowed})
        record("live_kyverno_credential_admission", outcomes)

        gitops_local.CTX = CTX
        password = secrets.token_urlsafe(24)
        gitops_local.gitea_admin(password)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        forward = subprocess.Popen(["kubectl", "--context", CTX, "port-forward", "-n", "gitops", "svc/git",
                                    f"{port}:3000"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(3)
        work = ROOT / ".tools" / ("amine-git-" + uuid.uuid4().hex)
        shutil.copytree(ROOT / "deploy/helm/sentinel-ops", work / "deploy/helm/sentinel-ops")
        values = work / "deploy/helm/sentinel-ops/values.yaml"
        remote = f"http://sentinel:{password}@127.0.0.1:{port}/sentinel/sentinel-orion.git"

        def git(*args):
            result = run(["git", "-c", "user.name=Amine local test", "-c", "user.email=amine@example.invalid",
                          *args], cwd=work, check=False)
            if result.returncode:
                raise RuntimeError(result.stderr.replace(password, "<redacted>"))
            return result.stdout.strip()

        git("init", "-b", "main")
        git("add", ".")
        git("commit", "-m", "Amine control-plane chart / local rotation")
        git("push", "--force", remote, "main")
        initial_revision = git("rev-parse", "HEAD")
        # Apply this one child app; leave the repository's other axes isolated.
        manifest = json.loads(k("create", "--dry-run=client", "-f", str(ROOT / "deploy/argocd/apps/sentinel-ops.yaml"),
                                "-o", "json").stdout)
        manifest["spec"]["source"]["repoURL"] = REMOTE
        manifest["spec"]["source"]["helm"]["parameters"] = [{"name": "imagePullPolicy", "value": "Never"}]
        apply(manifest)
        wait_for("Argo CD syncs the operations chart", synced, timeout=600)
        record("argocd_initial_sync", {"revision": initial_revision, "sync": "Synced", "health": "Healthy"})
        k("set", "env", "deploy/sentinel-ops", "-n", "sentinel-ops", "--containers=api", "LOG_LEVEL=ERROR")
        refresh()
        wait_for("Argo CD repairs drift", lambda: log_level() == "INFO", timeout=180)
        record("argocd_self_heal")
        values.write_text(values.read_text(encoding="utf-8").replace("logLevel: INFO", "logLevel: DEBUG"), encoding="utf-8")
        git("commit", "-am", "Amine rotation: enable debug logging")
        git("push", remote, "main")
        refresh()
        wait_for("Git change rolls out", lambda: log_level() == "DEBUG" and synced(), timeout=300)
        good_revision = git("rev-parse", "HEAD")
        record("git_driven_rollout", {"revision": good_revision})
        values.write_text(values.read_text(encoding="utf-8").replace('tag: "amine"', 'tag: "missing-image-fixture"'),
                          encoding="utf-8")
        git("commit", "-am", "Chaos fixture: unavailable candidate image")
        git("push", remote, "main")
        refresh()

        def bad_candidate():
            pods = json.loads(k("get", "pods", "-n", "sentinel-ops", "-o", "json").stdout)["items"]
            return any(status.get("state", {}).get("waiting", {}).get("reason") == "ErrImageNeverPull"
                       for pod in pods for status in pod.get("status", {}).get("containerStatuses", []))

        wait_for("bad Git candidate is detected", bad_candidate, timeout=180)
        bad_revision = git("rev-parse", "HEAD")
        git("revert", "--no-edit", "HEAD")
        git("push", remote, "main")
        refresh()
        wait_for("Git revert restores healthy deployment", synced, timeout=300)
        assert log_level() == "DEBUG"
        record("gitops_rollback_by_revert", {"failed_revision": bad_revision,
                                             "recovery_revision": git("rev-parse", "HEAD")})
        account = "system:serviceaccount:sentinel-ops:sentinel-ops"
        assert k("auth", "can-i", "patch", "deployments", "-n", "sentinel-ops", "--as", account,
                 check=False).stdout.strip() == "no"
        assert deployment()["spec"]["template"]["spec"]["automountServiceAccountToken"] is False
        record("least_privilege_service_account")

        namespace("sentinel-rollback")
        pod = good_pod("guarded", "sentinel-rollback")
        apply({"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {
            "name": "guarded", "namespace": "sentinel-rollback", "labels": {"sentinel.io/guarded-rollout": "true"}},
            "spec": {"replicas": 1, "selector": {"matchLabels": {"app": "guarded"}},
                     "template": {"metadata": {"labels": {"app": "guarded"}}, "spec": pod["spec"]}}})
        k("rollout", "status", "deploy/guarded", "-n", "sentinel-rollback", "--timeout=120s")
        guard = run([sys.executable, "scripts/rollout_guard.py", "--context", CTX, "--namespace",
                     "sentinel-rollback", "--deployment", "guarded", "--image",
                     "sentinel-sample-service:missing-image-fixture", "--timeout", "15", "--apply"], check=False)
        assert guard.returncode == 2, guard.stdout + guard.stderr
        record("guarded_rollout_auto_rollback", json.loads((ROOT / "docs/evidence/amine/rollout-guard.json").read_text()))
        evidence["application"] = app_status()
        evidence["result"] = "PASS"
    except Exception as exc:
        evidence["result"], evidence["error"] = "FAIL", str(exc)
        raise
    finally:
        if forward:
            forward.terminate()
        evidence["finished_at"] = dt.datetime.now(dt.UTC).isoformat()
        output.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
        print("Evidence: " + str(output), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["bootstrap", "images", "test"])
    command = parser.parse_args().command
    {"bootstrap": bootstrap, "images": load_images, "test": test}[command]()
