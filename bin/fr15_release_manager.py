#!/usr/bin/env python3
"""Record FR #15 release lifecycle evidence without performing external actions."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.fr15.release.manager import ReleaseManager, ReleaseManagerError  # noqa: E402


def _json_file(path: Optional[Path]) -> Optional[Dict[str, Any]]:
    if path is None:
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReleaseManagerError("input JSON is missing or unreadable: %s" % exc)
    if not isinstance(value, dict):
        raise ReleaseManagerError("input JSON must be an object")
    return value


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(description=__doc__)
    command.add_argument(
        "command",
        choices=[
            "discover",
            "assemble",
            "qualify",
            "candidate-ready",
            "remote-promote",
            "activation-ready",
            "active",
            "failed",
            "rolled-back",
        ],
    )
    command.add_argument("--state-file", required=True, type=Path)
    command.add_argument("--input-file", type=Path)
    command.add_argument("--authority-file", type=Path)
    command.add_argument("--event-id", required=True)
    command.add_argument("--recorded-at", required=True)
    return command


def main(argv: Optional[list] = None) -> int:
    args = parser().parse_args(argv)
    manager = ReleaseManager(
        args.state_file,
        trusted_remote_authority_sha256=os.environ.get(
            "FR15_TRUSTED_REMOTE_AUTHORITY_SHA256"
        ),
        trusted_activation_authority_sha256=os.environ.get(
            "FR15_TRUSTED_ACTIVATION_AUTHORITY_SHA256"
        ),
    )
    try:
        payload = _json_file(args.input_file)
        authority = _json_file(args.authority_file)
        common = {"event_id": args.event_id, "recorded_at": args.recorded_at}
        if args.command == "discover":
            if payload is None:
                raise ReleaseManagerError("discover input document is required")
            state = manager.discover(payload, **common)
        elif args.command == "assemble":
            if payload is None:
                raise ReleaseManagerError("assembly input document is required")
            state = manager.assemble(payload, **common)
        elif args.command == "qualify":
            if payload is None:
                raise ReleaseManagerError("qualification input document is required")
            state = manager.qualify(payload, **common)
        elif args.command == "candidate-ready":
            if payload is not None or authority is not None:
                raise ReleaseManagerError("candidate-ready accepts no input documents")
            state = manager.mark_candidate_ready(**common)
        elif args.command == "remote-promote":
            if payload is None:
                raise ReleaseManagerError("remote promotion receipt is required")
            state = manager.record_remote_promotion(
                payload,
                authority=authority,
                authority_token=os.environ.get("FR15_REMOTE_AUTHORITY_TOKEN"),
                **common,
            )
        elif args.command == "activation-ready":
            if authority is None:
                raise ReleaseManagerError("activation authority document is required")
            state = manager.mark_activation_ready(
                authority,
                authority_token=os.environ.get("FR15_ACTIVATION_AUTHORITY_TOKEN"),
                **common,
            )
        elif args.command == "active":
            if payload is None:
                raise ReleaseManagerError("activation receipt is required")
            state = manager.record_active(
                payload,
                authority=authority,
                authority_token=os.environ.get("FR15_ACTIVATION_AUTHORITY_TOKEN"),
                **common,
            )
        elif args.command == "failed":
            if payload is None:
                raise ReleaseManagerError("failure evidence is required")
            state = manager.record_failure(payload, **common)
        else:
            if payload is None:
                raise ReleaseManagerError("rollback evidence is required")
            state = manager.record_rolled_back(payload, **common)
        print(json.dumps(state, sort_keys=True))
        return 0
    except ReleaseManagerError as exc:
        print("FR15 release manager refused: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
