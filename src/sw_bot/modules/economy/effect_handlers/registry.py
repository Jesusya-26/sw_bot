"""The complete, immutable set of supported effect strategies."""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from sw_bot.modules.economy.effect_handlers.classes import ClassHandler
from sw_bot.modules.economy.effect_handlers.contracts import EffectHandler
from sw_bot.modules.economy.effect_handlers.element import ElementHandler
from sw_bot.modules.economy.effect_handlers.feature import FeatureHandler
from sw_bot.modules.economy.effect_handlers.inventory import InventoryHandler
from sw_bot.modules.economy.effect_handlers.reputation import ReputationHandler
from sw_bot.modules.economy.effect_handlers.stat import StatHandler
from sw_bot.modules.economy.effect_handlers.statistics import StatisticsHandler
from sw_bot.modules.economy.effect_handlers.technique import TechniqueHandler
from sw_bot.modules.economy.effect_handlers.wallet import WalletHandler

# Kind dispatch is the untyped boundary; strategies own concrete JSON contracts.
EFFECT_HANDLERS: Mapping[str, EffectHandler[Any]] = MappingProxyType(
    {
        "wallet": WalletHandler(),
        "stat": StatHandler(),
        "statistics": StatisticsHandler(),
        "reputation": ReputationHandler(),
        "class": ClassHandler(),
        "element": ElementHandler(),
        "feature": FeatureHandler(),
        "technique": TechniqueHandler(),
        "inventory": InventoryHandler(),
    }
)
