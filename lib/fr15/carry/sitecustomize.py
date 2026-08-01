"""Checkout-binding bootstrap for FR15 carry probe subprocesses."""
from __future__ import annotations

import os
import socket
import sys
from pathlib import Path


def _deny_inet_sockets(event, args):
    if event == "socket.__new__" and len(args) > 1 and args[1] in (socket.AF_INET, socket.AF_INET6):
        raise PermissionError("FR15 carry verification forbids AF_INET/AF_INET6 sockets")


checkout_value = os.environ.get("FR15_CARRY_CHECKOUT")
if checkout_value:
    sys.addaudithook(_deny_inet_sockets)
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
