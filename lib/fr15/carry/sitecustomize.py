"""Checkout-binding bootstrap for FR15 carry probe subprocesses."""
from __future__ import annotations

import os
import sys
from pathlib import Path

checkout_value = os.environ.get("FR15_CARRY_CHECKOUT")
if checkout_value:
    checkout = str(Path(checkout_value).resolve())
    # Editable-install finders can resolve Hermes modules ahead of a selected
    # checkout even when PYTHONPATH is correct. Remove those process-local
    # hooks before the immutable probe imports checkout code.
    sys.meta_path[:] = [
        finder
        for finder in sys.meta_path
        if not getattr(finder, "__module__", finder.__class__.__module__).startswith("__editable__")
    ]
    sys.path_hooks[:] = [
        hook
        for hook in sys.path_hooks
        if not getattr(hook, "__module__", "").startswith("__editable__")
    ]
    sys.path_importer_cache.clear()
    sys.path[:] = [checkout] + [
        entry
        for entry in sys.path
        if entry != checkout and not entry.startswith("__editable__")
    ]
