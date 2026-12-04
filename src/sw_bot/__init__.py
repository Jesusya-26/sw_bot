"""Expose the installed Shinobi Way backend version without starting any services."""

__all__ = [
    "__version__",
]

from .version import VERSION as __version__
