"""Release switches shared by the bot and the Mini App."""

import os

_TRUE = {"1", "true", "yes", "on"}


def world_map_enabled() -> bool:
    """Serve the public atlas unless the deployment explicitly disables it."""
    return os.getenv("WORLD_MAP_ENABLED", "1").strip().casefold() in _TRUE


def world_map_3d_enabled() -> bool:
    """Allow an environment to serve the atlas without its 3D mode."""
    return os.getenv("WORLD_MAP_3D_ENABLED", "1").strip().casefold() in _TRUE
