#!/usr/bin/env python3
"""Guardedly promote an accepted commit into a local disposable stable fork ref."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.fr15.promotion.controller import PromotionController, PromotionError  # noqa: E402


def _json_object(path: Path) -> Dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PromotionError("promotion input is missing or unreadable: %s" % exc)
    if not isinstance(value, dict):
        raise PromotionError("promotion input must be a JSON object")
    return value


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(description=__doc__)
    command.add_argument("--repository", required=True, type=Path)
    command.add_argument("--state-file", required=True, type=Path)
    command.add_argument("--input-file", required=True, type=Path)
    command.add_argument("--trusted-acceptance-sha256", required=True)
    return command


def main(argv: Optional[list] = None) -> int:
    args = parser().parse_args(argv)
    try:
        controller = PromotionController(
            args.repository,
            args.state_file,
            trusted_acceptance_sha256=args.trusted_acceptance_sha256,
        )
        state = controller.promote(_json_object(args.input_file))
    except PromotionError as exc:
        print("FR15 stable promotion refused: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps(state, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
