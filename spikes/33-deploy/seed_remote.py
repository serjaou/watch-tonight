"""Run scripts/seed_skeleton.py against MONGODB_URI in .env using a throwaway DB name.

Never prints .env lines or URIs.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def _read_env_key(name: str) -> str:
    env_val = os.environ.get(name)
    if env_val:
        return env_val.strip()
    for line in Path(".env").read_text(encoding="utf-8").split("\n"):
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and stripped.startswith(f"{name}="):
            return stripped.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit(f"{name} not found in .env or environment.")


def main() -> None:
    db_name = sys.argv[1] if len(sys.argv) > 1 else "watch_tonight_spike33"
    env = dict(os.environ)
    env["WATCH_TONIGHT_MONGODB_URI"] = _read_env_key("MONGODB_URI")
    env["WATCH_TONIGHT_MONGODB_DATABASE"] = db_name
    env["PYTHONUTF8"] = "1"
    raise SystemExit(
        subprocess.call(
            [sys.executable, "scripts/seed_skeleton.py", "--allow-remote"],
            env=env,
        )
    )


if __name__ == "__main__":
    main()
