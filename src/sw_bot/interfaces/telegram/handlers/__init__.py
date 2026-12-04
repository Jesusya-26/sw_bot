"""Explicit Telegram handler registration."""

from aiogram import Router

from .application import create_router as create_application_router
from .characters import create_router as create_characters_router
from .system import create_router as create_system_router


def get_routers() -> list[Router]:
    """Create the routers included in the Telegram dispatcher."""
    return [create_system_router(), create_characters_router(), create_application_router()]
