"""Preview or apply a guarded local deployment rollout, compensating on failure.

Requires an explicit kind context, namespace and opt-in workload label. Refuses
Argo-managed workloads: their rollback must be a Git revert to avoid self-heal
fighting the remediation. Uses resourceVersion tests to avoid overwriting drift.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context", required=True)
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--deployment", required=True)
    parser.add_argument("--container", default="api")
    parser.add_argument("--image", required=True)
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("docs/evidence/amine/rollout-guard.json"))
    args = parser.parse_args()
    if not args.context.startswith("kind-"):
        parser.error("this reference guard only applies to explicit local kind contexts")
    base = ["kubectl", "--context", args.context, "-n", args.namespace]
    evidence = {"at": dt.datetime.now(dt.UTC).isoformat(), "context": args.context,
                "namespace": args.namespace, "deployment": args.deployment, "candidate": args.image}

    def run(argv):
        return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=max(180, args.timeout+15))

    def get():
        result = run([*base, "get", "deploy", args.deployment, "-o", "json"])
        if result.returncode:
            raise RuntimeError(result.stderr)
        return json.loads(result.stdout)

    def change(expected: str, replacement: str):
        current = get()
        containers = current["spec"]["template"]["spec"]["containers"]
        index = next(i for i, item in enumerate(containers) if item["name"] == args.container)
        if containers[index]["image"] != expected:
            raise RuntimeError("concurrent image change detected; refusing to overwrite it")
        patch = [
            {"op": "test", "path": "/metadata/resourceVersion", "value": current["metadata"]["resourceVersion"]},
            {"op": "replace", "path": f"/spec/template/spec/containers/{index}/image", "value": replacement},
        ]
        result = run([*base, "patch", "deployment", args.deployment, "--type=json", "-p", json.dumps(patch)])
        if result.returncode:
            raise RuntimeError(result.stderr)

    try:
        deployment = get()
        metadata = deployment["metadata"]
        if metadata.get("labels", {}).get("sentinel.io/guarded-rollout") != "true":
            raise ValueError("workload lacks sentinel.io/guarded-rollout=true")
        if metadata.get("annotations", {}).get("argocd.argoproj.io/tracking-id") or metadata.get(
            "labels", {}
        ).get("argocd.argoproj.io/instance"):
            raise ValueError("Argo-managed deployment: roll back with a Git revert")
        original = next(c["image"] for c in deployment["spec"]["template"]["spec"]["containers"]
                        if c["name"] == args.container)
        evidence["original"] = original
        if not args.apply:
            evidence["result"] = "DRY_RUN"
            return 0
        change(original, args.image)
        rollout = run([*base, "rollout", "status", "deploy/" + args.deployment, f"--timeout={args.timeout}s"])
        if rollout.returncode == 0:
            evidence["result"] = "SUCCEEDED"
            return 0
        evidence["rollout_failure"] = (rollout.stdout + rollout.stderr)[-3000:]
        change(args.image, original)
        recovered = run([*base, "rollout", "status", "deploy/" + args.deployment, "--timeout=120s"])
        if recovered.returncode:
            raise RuntimeError("rollback verification failed: " + recovered.stderr)
        evidence["result"] = "ROLLED_BACK"
        return 2  # Promotion failed even though service recovery succeeded.
    except Exception as exc:
        evidence["result"], evidence["error"] = "FAILED", str(exc)
        raise
    finally:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
        print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    raise SystemExit(main())
