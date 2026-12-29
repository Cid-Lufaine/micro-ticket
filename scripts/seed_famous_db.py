"""Loads up to all 1,000 famous user profiles + 120 band/artist managers strictly via service HTTP APIs.

Respects database-per-service ownership (no direct writes to auth-db or profile-db and no extra databases):
  1. Exports the deterministic JSON datasets in scripts/data/.
  2. Runs scripts/seed_users.py inside the `tools` container against auth-service and profile-service HTTP APIs.
  3. Runs profile-service's own `app.demo_seed` (profile-demo-seed) to create both >= 24 h eligible
     and < 24 h recent friendships through profile-service's outbox.

Usage:
  python3 scripts/seed_famous_db.py [--users 1135]   (Windows, from Git Bash: py scripts/seed_famous_db.py)
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path

from famous_catalog import export_json

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
DATA_DIR = ROOT / "data"


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed famous users and artist managers via service HTTP APIs")
    parser.add_argument(
        "--users",
        type=int,
        default=1135,
        help="Target total accounts (15 core + 1,000 famous users + 120 band/artist managers = 1,135)",
    )
    args = parser.parse_args()

    users_path, artists_path = export_json(DATA_DIR)
    print(f"Exported datasets -> {users_path.name}, {artists_path.name}")

    subprocess.run(
        # which(): Windows would look for its own bash (WSL) before the one of the PATH.
        [shutil.which("bash") or "bash", (ROOT / "run.sh").as_posix(), "seed-users", "--users", str(args.users)],
        cwd=REPO,
        check=True,
    )
    subprocess.run(
        [
            "docker", "compose", "--env-file", str(REPO / ".env"),
            "-f", str(REPO / "deploy/platform/compose.yaml"),
            "run", "--rm", "--no-deps", "profile-demo-seed",
        ],
        cwd=REPO,
        check=True,
    )


if __name__ == "__main__":
    main()
