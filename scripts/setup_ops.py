"""Create the local control-plane secret once; never print or commit it."""
from __future__ import annotations

import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
target = ROOT / ".secrets/sentinel_ops_token"
target.parent.mkdir(exist_ok=True)
target.parent.chmod(0o700)
if not target.exists():
    with target.open("x", encoding="utf-8") as stream:
        stream.write(secrets.token_urlsafe(48))
    print("Created .secrets/sentinel_ops_token (not displayed).")
else:
    print("Existing local control-plane token preserved.")
# Compose secrets backed by files retain the host mode on Linux. The parent
# is private to the operator; the mounted file must be readable by UID 10001
# (API) and UID 65534 (Alertmanager), which receive only this selected file.
target.chmod(0o644)
print("Start: docker compose -f docker-compose.yml -f compose.ops.yml up -d --build")
