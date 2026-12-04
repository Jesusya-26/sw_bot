"""Expose the shared backend exception used by application and integration adapters."""

from .base import BackendError

__all__ = [
    "BackendError",
]
