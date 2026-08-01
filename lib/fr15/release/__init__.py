"""FR #15 local release-state manager public API."""

from .manager import ReleaseManager, ReleaseManagerError, canonical_json

__all__ = ["ReleaseManager", "ReleaseManagerError", "canonical_json"]
