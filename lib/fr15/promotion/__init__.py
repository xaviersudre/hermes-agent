"""Local, fail-closed FR #15 stable-fork promotion primitives."""

from .controller import PromotionController, PromotionError, canonical_json

__all__ = ["PromotionController", "PromotionError", "canonical_json"]
