"""Stage a minimal Docker build context under spikes/33-deploy/data/ctx (gitignored).

Needed because this Mac has Docker CLI without `buildx`, so legacy `docker build` does not read
`spikes/33-deploy/Dockerfile.dockerignore` and would otherwise upload `.venv` + `spikes/` (~633 MB).
"""

from __future__ import annotations

import shutil
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
CTX = REPO_ROOT / "spikes" / "33-deploy" / "data" / "ctx"


def _copy_file(rel: str, dst_rel: str | None = None) -> None:
    src = REPO_ROOT / rel
    dst = CTX / (dst_rel or rel)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def main() -> None:
    if CTX.exists():
        shutil.rmtree(CTX)
    CTX.mkdir(parents=True, exist_ok=True)

    _copy_file("pyproject.toml")
    _copy_file("uv.lock")
    _copy_file("README.md")
    _copy_file("scripts/serve_atlas.py")
    _copy_file("spikes/33-deploy/Dockerfile", "Dockerfile")
    _copy_file("spikes/33-deploy/bench_threads.py")
    _copy_file("spikes/33-deploy/spike_server.py")

    shutil.copytree(
        REPO_ROOT / "src",
        CTX / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    print(f"Staged Docker build context at {CTX}")


if __name__ == "__main__":
    main()
