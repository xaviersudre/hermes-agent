#!/usr/bin/env python3
"""Exit 0 only when FR #9 profile-runtime isolation is incorporated.

Exit 1 means the selected checkout has the known pre-FR9 behavior. Exit 2 means
that checkout selection, import provenance, or runtime behavior is ambiguous.
"""
from __future__ import annotations

import importlib
import sys
import traceback
from pathlib import Path


def inside(module: object, repo: Path) -> bool:
    try:
        Path(getattr(module, "__file__")).resolve().relative_to(repo)
        return True
    except (TypeError, ValueError):
        return False


def load_checkout(repo: Path):
    for name in list(sys.modules):
        if name == "agent" or name.startswith("agent.") or name == "hermes_constants":
            sys.modules.pop(name, None)
    sys.path[:] = [str(repo)] + [
        entry
        for entry in sys.path
        if entry and "site-packages" not in entry and "dist-packages" not in entry
    ]
    scope = importlib.import_module("agent.plugin_profile_scope")
    constants = importlib.import_module("hermes_constants")
    if not inside(scope, repo) or not inside(constants, repo):
        raise RuntimeError(
            "probe import escaped selected checkout: "
            f"scope={getattr(scope, '__file__', None)} "
            f"constants={getattr(constants, '__file__', None)}"
        )
    return scope


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: test_fr9_behavior_probe.py REPO", file=sys.stderr)
        return 2
    repo = Path(sys.argv[1]).resolve()
    try:
        scope = load_checkout(repo)
    except ModuleNotFoundError as exc:
        if exc.name == "agent.plugin_profile_scope":
            print(f"selected checkout lacks FR9 module: {repo}", file=sys.stderr)
            return 1
        traceback.print_exc()
        return 2
    except Exception:
        traceback.print_exc()
        return 2

    required = (
        "ProfileKey",
        "ProfileProviderRegistry",
        "bind_profile_key",
        "bound_to_profile",
        "current_profile_key",
        "provider_registration_transaction",
    )
    missing = [name for name in required if not hasattr(scope, name)]
    if missing:
        print(
            f"selected checkout lacks FR9 behavior ({', '.join(missing)}): {repo}",
            file=sys.stderr,
        )
        return 1

    try:
        registry = scope.ProfileProviderRegistry()
        alpha = object()
        beta = object()
        registry.register("same", alpha, profile_key="alpha")
        registry.register("same", beta, profile_key="beta")
        if registry.get("same", profile_key="alpha") is not alpha:
            return 1
        if registry.get("same", profile_key="beta") is not beta:
            return 1
        try:
            with scope.provider_registration_transaction("alpha"):
                registry.register("same", object(), profile_key="alpha")
                raise RuntimeError("probe rollback")
        except RuntimeError as exc:
            if str(exc) != "probe rollback":
                raise
        if registry.get("same", profile_key="alpha") is not alpha:
            return 1
        with scope.bind_profile_key("alpha"):
            callback = scope.bound_to_profile(lambda: scope.current_profile_key())
        with scope.bind_profile_key("beta"):
            if callback() != scope.ProfileKey("alpha"):
                return 1
            if scope.current_profile_key() != scope.ProfileKey("beta"):
                return 1
        return 0
    except Exception:
        traceback.print_exc()
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
