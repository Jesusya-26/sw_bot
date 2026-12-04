"""Explicit HTTP router registration."""

from . import system
from .routers import routers_list

list_of_routers = routers_list

__all__ = ["list_of_routers"]
