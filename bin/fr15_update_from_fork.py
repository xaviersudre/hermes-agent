#!/usr/bin/env python3
"""Run one local-only FR15 fork-aware updater transaction in a disposable sandbox."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.fr15.updater.transaction import ForkAwareUpdater, UpdaterError  # noqa: E402


def _object(path: Path) -> Dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise UpdaterError("JSON input is missing or unreadable: %s" % exc)
    if not isinstance(value, dict):
        raise UpdaterError("JSON input must be an object")
    return value


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(description=__doc__)
    command.add_argument("--policy", required=True, type=Path)
    command.add_argument("--plan", required=True, type=Path)
    return command


def main(argv: Optional[list] = None) -> int:
    arguments = parser().parse_args(argv)
    try:
        receipt = ForkAwareUpdater(_object(arguments.policy)).run(_object(arguments.plan))
    except (UpdaterError, OSError) as exc:
        print("FR15 fork-aware updater refused: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps(receipt, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
