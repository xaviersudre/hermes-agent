#!/usr/bin/env python3
"""Assemble an immutable FR #15 carry candidate from FR #12 artifacts."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lib.fr15.carry import AssemblyError, CarryAssembler


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description=__doc__)
    value.add_argument("--repo", type=Path, required=True)
    value.add_argument("--source-repo", type=Path, required=True)
    value.add_argument("--artifact-dir", type=Path, required=True)
    value.add_argument("--set-manifest", default="carry-set.json")
    value.add_argument("--set-sha256", required=True)
    value.add_argument("--upstream-ref", required=True)
    value.add_argument("--output-dir", type=Path, required=True)
    value.add_argument("--python", default=sys.executable)
    return value


def main() -> int:
    args = parser().parse_args()
    try:
        result = CarryAssembler(
            repo=args.repo,
            source_repo=args.source_repo,
            artifact_dir=args.artifact_dir,
            set_manifest=args.set_manifest,
            set_sha256=args.set_sha256,
            upstream_ref=args.upstream_ref,
            output_dir=args.output_dir,
            python=args.python,
        ).assemble()
    except AssemblyError as exc:
        print(f"FR15 carry assembly failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
