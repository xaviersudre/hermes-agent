#!/usr/bin/env python3
"""Run the FR #15 release qualification matrix in a fresh disposable workspace."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from fr15.qualification import QualificationError, ReleaseQualificationHarness  # noqa: E402


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description=__doc__)
    value.add_argument("--workspace", required=True, type=Path)
    value.add_argument("--manager", required=True, type=Path)
    value.add_argument("--matrix", required=True, type=Path)
    value.add_argument("--expected-outcomes", required=True, type=Path)
    value.add_argument("--outside-sentinel", type=Path)
    return value


def main() -> int:
    args = parser().parse_args()
    try:
        report = ReleaseQualificationHarness(
            workspace=args.workspace,
            manager_path=args.manager,
            matrix_path=args.matrix,
            expected_outcomes_path=args.expected_outcomes,
            outside_sentinel=args.outside_sentinel,
        ).run()
    except QualificationError as exc:
        print("FR15 qualification failed: {}".format(exc), file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
