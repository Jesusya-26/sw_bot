"""Explicit HTTP router registration."""

from . import sway, system
from .routers import routers_list

list_of_routers = routers_list

__all__ = ["list_of_routers"]
