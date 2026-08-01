#!/usr/bin/env python3
"""Build or deduplicate one local FR15 fork-sync candidate from an exact upstream SHA."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.fr15.sync import SynchronizationController, SynchronizationError  # noqa: E402


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(description=__doc__)
    command.add_argument("--upstream-checkout", type=Path, required=True)
    command.add_argument("--upstream-sha", required=True)
    command.add_argument("--source-repo", type=Path, required=True)
    command.add_argument("--artifact-dir", type=Path, required=True)
    command.add_argument("--set-manifest", default="carry-set.json")
    command.add_argument("--set-sha256", required=True)
    command.add_argument("--state-dir", type=Path, required=True)
    command.add_argument("--policy", type=Path, required=True)
    command.add_argument("--python", default=sys.executable)
    return command


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        result = SynchronizationController(
            upstream_checkout=args.upstream_checkout,
            upstream_sha=args.upstream_sha,
            source_repo=args.source_repo,
            artifact_dir=args.artifact_dir,
            set_manifest=args.set_manifest,
            set_sha256=args.set_sha256,
            state_dir=args.state_dir,
            policy_path=args.policy,
            python=args.python,
        ).run()
    except SynchronizationError as exc:
        print(f"FR15 fork synchronization refused: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
