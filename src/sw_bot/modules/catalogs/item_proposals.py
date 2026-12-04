"""Validate reviewed item mechanics separately from personal instance additions."""

from copy import deepcopy

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.messages import text

from .admin_contract import normalize_definition

REQUIRED = ("catalog_kind", "name", "description", "category", "weight", "is_wearable", "is_container")


def normalize_proposal(metadata, *, owner_user_id):
    """Require a complete item and derive private ownership from the request subject."""
    values = deepcopy(metadata)
    if "owner_user_id" in values:
        raise ApplicationValidationError(text("item_proposal.owner_forbidden"))
    missing = [key for key in REQUIRED if key not in values or values[key] is None or values[key] == ""]
    if missing:
        raise ApplicationValidationError(text("item_proposal.incomplete"))
    if values["catalog_kind"] not in {"unique", "special_order"}:
        raise ApplicationValidationError(text("item_proposal.kind_required"))
    if values["catalog_kind"] == "unique" and owner_user_id is None:
        raise ApplicationValidationError(text("item_proposal.owner_required"))
    values["owner_user_id"] = owner_user_id if values["catalog_kind"] == "unique" else None
    profile = values.pop("container_profile", None)
    component = values.pop("puppet_component_profile", None)
    if values["is_container"] and (values.get("capacity") is None or profile is None):
        raise ApplicationValidationError(text("item_proposal.storage_required"))
    if not values["is_wearable"] and values.get("equipment_group") is not None:
        raise ApplicationValidationError(text("item_proposal.group_forbidden"))
    if values["is_wearable"] and "equipment_group" not in values:
        raise ApplicationValidationError(text("item_proposal.group_required"))
    return normalize_definition(
        "item", {"fields": values, "container_profile": profile, "puppet_component_profile": component}
    )
