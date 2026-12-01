"""Load the credentials and the workflow into an n8n instance through its CLI, then publish (activate) the workflow.

    LLM_API_KEY=... META_ACCESS_TOKEN=... python scripts/setup_n8n.py --n8n "npx n8n"

Secrets come only from the environment. They are written to a temporary file that n8n encrypts on import,
and the file is deleted before this script returns, whether the import worked or not.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from build import LLM_CRED, META_CRED, OUT, WORKFLOW_ID  # noqa: E402


def run(cmd: list[str]) -> None:
    print("$", " ".join(cmd[:4]), "...", flush=True)
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        print(r.stdout[-2000:], r.stderr[-2000:], file=sys.stderr)
        raise SystemExit(f"command failed: {' '.join(cmd[:4])}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n8n", default="npx n8n", help="how to invoke the n8n CLI")
    a = ap.parse_args()
    n8n = shlex.split(a.n8n, posix=os.name != "nt")
    llm_key = os.environ.get("LLM_API_KEY")
    meta_token = os.environ.get("META_ACCESS_TOKEN", "mock-token")
    if not llm_key:
        raise SystemExit("set LLM_API_KEY (any value for the mock)")
    llm = LLM_CRED["httpHeaderAuth"]
    meta = META_CRED["httpQueryAuth"]
    creds = [
        {"id": llm["id"], "name": llm["name"], "type": "httpHeaderAuth",
         "data": {"name": "Authorization", "value": f"Bearer {llm_key}"}},
        {"id": meta["id"], "name": meta["name"], "type": "httpQueryAuth",
         "data": {"name": "access_token", "value": meta_token}},
    ]
    fd, path = tempfile.mkstemp(suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(creds, f)
        run(n8n + ["import:credentials", f"--input={path}"])
    finally:
        os.remove(path)
    run(n8n + ["import:workflow", f"--input={OUT}"])
    run(n8n + ["publish:workflow", f"--id={WORKFLOW_ID}"])
    print("workflow imported and published:", WORKFLOW_ID)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
