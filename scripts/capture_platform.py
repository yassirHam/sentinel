"""Capture the verified local Argo CD application without displaying credentials."""
from __future__ import annotations

import argparse
import os
import socket
import subprocess
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--service", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    forward = subprocess.Popen(["kubectl", "--context", "kind-sentinel-amine", "port-forward", "-n", "argocd",
                                "svc/argocd-server", f"{port}:443"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    break
            except OSError:
                time.sleep(0.5)
        else:
            raise RuntimeError("Argo CD port-forward did not become ready")
        environment = dict(os.environ, ARGOCD_URL=f"https://127.0.0.1:{port}")
        subprocess.run(["node", "scripts/capture_ops.cjs", args.service], check=True, env=environment,
                       cwd=Path(__file__).resolve().parents[1], timeout=180)
    finally:
        forward.terminate()
        forward.wait(timeout=10)


if __name__ == "__main__":
    main()
