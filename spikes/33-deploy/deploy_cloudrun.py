"""Deploy the throwaway Cloud Run service using a gitignored --env-vars-file (no secrets in args).

Supports:
  --mode unchanged   -> default CMD (scripts.serve_atlas:create)
  --mode spike       -> spike_server:create (adds /_spike/stats and /_spike/bench-threads)
  --memory 512Mi|1Gi
  --cpu 1|2
  --image <full Artifact Registry image URI>
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
from pathlib import Path

DATA_DIR = Path("spikes/33-deploy/data")


def _read_env_key(name: str) -> str:
    env_val = os.environ.get(name)
    if env_val:
        return env_val.strip()
    for line in Path(".env").read_text(encoding="utf-8").split("\n"):
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and stripped.startswith(f"{name}="):
            return stripped.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit(f"{name} not found in .env or environment.")


def _get_or_create_token() -> str:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tok_path = DATA_DIR / "spike_token.txt"
    if tok_path.exists():
        return tok_path.read_text(encoding="utf-8").strip()
    token = secrets.token_urlsafe(24)
    tok_path.write_text(token, encoding="utf-8")
    return token


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", default="watch-tonight-spike33")
    parser.add_argument("--region", default="europe-west1")
    parser.add_argument("--service", default="watch-tonight-spike33")
    parser.add_argument("--image", required=True)
    parser.add_argument("--memory", default="512Mi")
    parser.add_argument("--cpu", default="1")
    parser.add_argument("--db", default="watch_tonight_spike33")
    parser.add_argument("--mode", choices=["unchanged", "spike"], default="unchanged")
    parser.add_argument("--no-cpu-boost", action="store_true")
    args = parser.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    env_file = DATA_DIR / "cloudrun_env.yaml"
    env_map = {
        "WATCH_TONIGHT_MONGODB_URI": _read_env_key("MONGODB_URI"),
        "WATCH_TONIGHT_MONGODB_DATABASE": args.db,
        "OPENAI_API_KEY": _read_env_key("OPENAI_API_KEY"),
    }
    if args.mode == "spike":
        env_map["SPIKE_METRICS_TOKEN"] = _get_or_create_token()
        env_map["PYTHONPATH"] = "/app:/app/spikes/33-deploy"

    # YAML 1.2 is a strict superset of JSON, so json.dumps safely escapes any special chars.
    env_lines = [f"{k}: {json.dumps(v)}" for k, v in env_map.items()]
    env_file.write_text("\n".join(env_lines) + "\n", encoding="utf-8")

    cmd = [
        "gcloud",
        "run",
        "deploy",
        args.service,
        f"--project={args.project}",
        f"--region={args.region}",
        f"--image={args.image}",
        "--platform=managed",
        "--allow-unauthenticated",
        "--port=8080",
        f"--cpu={args.cpu}",
        f"--memory={args.memory}",
        "--min-instances=0",
        "--max-instances=1",
        "--concurrency=10",
        "--timeout=120",
        "--cpu-throttling",
        f"--env-vars-file={env_file}",
    ]
    if args.no_cpu_boost:
        cmd.append("--no-cpu-boost")
    else:
        cmd.append("--cpu-boost")

    if args.mode == "spike":
        cmd.append("--command=sh")
        cmd.append(
            "--args=-c,exec .venv/bin/uvicorn --factory spike_server:create --host 0.0.0.0 --port ${PORT:-8080}"
        )
    else:
        cmd.append("--command=sh")
        cmd.append(
            "--args=-c,exec .venv/bin/uvicorn --factory scripts.serve_atlas:create --host 0.0.0.0 --port ${PORT:-8080}"
        )

    try:
        rc = subprocess.call(cmd)
    finally:
        if env_file.exists():
            env_file.unlink()
    raise SystemExit(rc)


if __name__ == "__main__":
    main()
