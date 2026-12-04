"""JSON effect contracts and the transaction-scoped strategy interface."""

from abc import ABC, abstractmethod
from collections.abc import Hashable
from dataclasses import dataclass, field
from typing import Any, Generic, Literal, NotRequired, TypedDict, TypeVar

from sqlalchemy.ext.asyncio import AsyncConnection

from sw_bot.application.identity import Actor
from sw_bot.database.base import DeclarativeBase
from sw_bot.modules.workflow.storage import add


class WalletEffect(TypedDict):
    """Represent a signed change to a character's wallet in whole ryo."""

    kind: Literal["wallet"]
    character_id: int
    amount_ryo: int
    expected_balance_ryo: NotRequired[int]


class StatEffect(TypedDict):
    """Represent a decimal adjustment to one named component of a character stat."""

    kind: Literal["stat"]
    character_id: int
    stat_type_id: int
    component: Literal["base", "bonus", "temporary"]
    delta: NotRequired[str]
    mode: NotRequired[Literal["set"]]
    value: NotRequired[str | None]
    expected_value: NotRequired[str | None]


class ReputationEffect(TypedDict):
    """Represent a decimal change to a character's reputation in one village."""

    kind: Literal["reputation"]
    character_id: int
    village_id: int
    delta: str
    expected_value: NotRequired[str]


class ClassEffect(TypedDict):
    """Describe a new class acquisition or the revocation of an existing one."""

    kind: Literal["class"]
    character_id: int
    class_id: int
    action: Literal["add", "remove"]
    character_class_id: NotRequired[int | None]


class ElementEffect(TypedDict):
    """Describe a grant or removal of an element in a character's current membership."""

    kind: Literal["element"]
    character_id: int
    element_id: int
    action: Literal["add", "remove", "update"]
    grant_type: NotRequired[str | None]
    stage_code: NotRequired[str | None]
    expected_stage_code: NotRequired[str | None]


class FeatureEffect(TypedDict):
    """Describe the creation, update or retirement of an individual character feature."""

    kind: Literal["feature"]
    character_id: int
    action: Literal["add", "update", "remove"]
    feature_id: NotRequired[int | None]
    feature_type: NotRequired[str | None]
    name: NotRequired[str | None]
    description: NotRequired[str | None]
    expected_state: NotRequired[dict[str, str]]


class TechniqueEffect(TypedDict):
    """Describe a technique grant, removal or progress update in the appropriate catalog."""

    kind: Literal["technique"]
    character_id: int
    action: Literal["grant", "remove", "progress", "update"]
    technique_kind: Literal["combat", "social"]
    combat_technique_id: NotRequired[int | None]
    social_technique_id: NotRequired[int | None]
    training_posts_delta: NotRequired[int | None]
    learning_status: NotRequired[Literal["known", "learning"] | None]
    initial_training_posts: NotRequired[int | None]
    changes: NotRequired[dict[str, str | int | None]]
    expected_state: NotRequired[dict[str, str | int | None]]


class StatisticsEffect(TypedDict):
    """Replace one reviewed aggregate outcome counter."""

    kind: Literal["statistics"]
    character_id: int
    mission_rank: str | None
    counter: str
    expected_count: int | None
    count: int | None


class InventoryEffect(TypedDict):
    """Describe a catalog addition or a revision-bound change to a concrete item."""

    kind: Literal["inventory"]
    character_id: int
    action: Literal["add", "update", "remove"]
    inventory_item_id: NotRequired[int | None]
    item_template_id: NotRequired[int | None]
    quantity: NotRequired[str | None]
    changes: NotRequired[dict[str, Any]]
    expected_state: NotRequired[str | None]


Effect = (
    WalletEffect
    | StatEffect
    | ReputationEffect
    | ClassEffect
    | ElementEffect
    | FeatureEffect
    | TechniqueEffect
    | InventoryEffect
    | StatisticsEffect
)
EffectT = TypeVar("EffectT", bound=Effect)


class EffectChange(TypedDict, Generic[EffectT]):
    """Pair a normalized effect with its ordered before-and-after projection."""

    effect: EffectT
    before: Any
    after: Any


@dataclass
class EffectContext:
    """Share locks and ordered projections within the caller's transaction."""

    connection: AsyncConnection
    actor: Actor
    lock: bool = False
    projected: dict[Hashable, Any] = field(default_factory=dict)

    def advance(self, key: Hashable, initial: Any, delta: Any) -> tuple[Any, Any]:
        """Project each delta over all preceding effects on the same value."""
        before = self.projected.get(key, initial)
        after = before + delta
        self.projected[key] = after
        return before, after


class EffectHandler(ABC, Generic[EffectT]):
    """Keep a kind's validation, projection, and persistence together."""

    fields: frozenset[str]
    model: type[DeclarativeBase]

    @abstractmethod
    def normalize(self, effect: dict[str, Any]) -> EffectT:
        """Validate kind-specific fields and return a JSON-safe effect."""

    def exclusive_target(self, _effect: EffectT) -> Hashable | None:
        """Return an object that may be changed only once per decision."""
        return None

    @abstractmethod
    async def project(self, context: EffectContext, effect: EffectT) -> tuple[Any, Any]:
        """Validate current state and compute the ordered before/after values."""

    @abstractmethod
    async def apply(
        self, context: EffectContext, request_id: int, change: EffectChange[EffectT], effect_id: int
    ) -> None:
        """Persist a validated change on the existing transaction."""

    async def persist(self, context: EffectContext, request_id: int, change: EffectChange[EffectT]) -> None:
        """Record the immutable effect before changing its subject."""
        values = {key: value for key, value in change["effect"].items() if key != "kind"}
        effect_id = await add(context.connection, self.model, request_id=request_id, **values)
        await self.apply(context, request_id, change, effect_id)
