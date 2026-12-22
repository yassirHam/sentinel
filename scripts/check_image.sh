#!/usr/bin/env bash
set -euo pipefail
python tools/tools.py install --only hadolint trivy syft
export PATH="$PWD/.tools/bin:$PATH"
hadolint Dockerfile
trivy fs --scanners vuln,secret,misconfig --skip-dirs .tools --severity HIGH,CRITICAL .
docker build --build-arg REVISION="${GITHUB_SHA:-$(git rev-parse HEAD)}" -t sentinel:check .
trivy image --ignore-unfixed --severity HIGH,CRITICAL --exit-code 1 sentinel:check
syft docker:sentinel:check -o spdx-json=/tmp/sbom.json
