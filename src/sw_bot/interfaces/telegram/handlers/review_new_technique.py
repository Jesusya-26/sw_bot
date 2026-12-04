"""Edit a proposed technique definition without changing the dossier until confirmation."""

from copy import deepcopy
from decimal import Decimal, InvalidOperation

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.interfaces.telegram.style import BlockText
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.admin_contract import field_specs
from sw_bot.modules.catalogs.element_controls import control_stat_label
from sw_bot.modules.catalogs.technique_rules import normalize_combat_values
from sw_bot.modules.catalogs.technique_taxonomy import SUBTYPE_TYPES

from .form_catalog_admin import display_value
from .form_common import choose_state
from .review_reference_views import confirm_reference, excerpt, reference_matches

MENU = "review_new_technique"
INPUT = "review_new_technique_field"
PAGE_SIZE = 6
GROUPS = {
    "basics": copy_text("technique_proposal.basics"),
    "mechanics": copy_text("technique_proposal.mechanics"),
    "access": copy_text("technique_proposal.access"),
    "description": copy_text("village_management_fields.text_10"),
}
MECHANICS = {
    "activation_chakra_cost",
    "activation_cost_override",
    "maintenance_chakra_cost",
    "maintenance_cost_override",
    "maintenance_enabled",
    "attack_speed",
    "chakra_control_stat_id",
}
ACCESS = {"access_reviewed", "owner_character_id", "author_character_id", "clan_id", "required_element_id"}
REFERENCE_KEYS = {
    "author": "character_id",
    "clan": "clan_id",
    "element": "element_id",
    "chakra_control": "stat_type_id",
}
FIELD_LABELS = {
    "clan_id": copy_text("technique_proposal.clan"),
    "owner_character_id": copy_text("technique_proposal.unique"),
    "required_element_id": copy_text("technique_proposal.element"),
    "chakra_control_stat_id": copy_text("technique_proposal.control"),
    "author_character_id": copy_text("technique_proposal.author"),
    "maintenance_cost_override": copy_text("technique_proposal.upkeep_override"),
}
TECHNIQUE_HEADINGS = {
    "combat": copy_text("technique_proposal.combat"),
    "social": copy_text("technique_proposal.social"),
}


def _group(field):
    """Keep combat mechanics and access separate from identity and rules text."""
    if field in MECHANICS:
        return "mechanics"
    if field in ACCESS:
        return "access"
    return "description" if field == "description" else "basics"


def _specs(kind, is_superadmin):
    """Use the catalog model's real fields and display their proposal-specific controls."""
    specs = {}
    for spec in field_specs(kind, include_internal=True):
        field = spec["path"].split(".", 1)[1]
        if field == "chakra_control_required":
            continue
        if field in FIELD_LABELS:
            spec["label"] = FIELD_LABELS[field]
        if field == "maintenance_chakra_cost" or (field == "access_reviewed" and not is_superadmin):
            spec["readonly"] = True
        specs[field] = spec
    return specs


def _initial_fields(reference, specs):
    """Prefer the saved definition and retain known facts from the grouped dossier source."""
    source = reference.get("canonical_metadata", reference.get("metadata", {}))
    resolution = reference.get("resolution") or {}
    saved = resolution.get("metadata", {}) if resolution.get("create_new") else {}
    fields = {key: source[key] for key in specs if source.get(key) is not None}
    fields.setdefault("name", reference["reference"])
    fields.update({key: saved[key] for key in specs if key in saved})
    if "owner_character_id" in specs:
        fields["owner_dossier"] = saved.get("owner_dossier") is True
    if reference["kind"] == "combat":
        if "chakra_control_stat_id" not in saved or "chakra_control_name" in saved:
            fields["chakra_control_name"] = saved.get("chakra_control_name", source.get("chakra_control_name"))
        if "maintenance_cost_override" not in saved and "maintenance_chakra_cost" in saved:
            fields["maintenance_cost_override"] = saved["maintenance_chakra_cost"]
        fields.setdefault("maintenance_cost_override", source.get("maintenance_cost_override"))
    for key, spec in specs.items():
        if spec["type"] == "boolean" and not spec["nullable"]:
            fields.setdefault(key, False)
    return fields


class _TechniqueEditor:
    """One revision-bound transition in the proposed technique card."""

    def __init__(self, message, services, telegram_id, state):
        """Bind the output channel and copy the pending conversation."""
        self.message = message
        self.services = services
        self.telegram_id = telegram_id
        self.state = state
        self.data = deepcopy(state.payload)
        self.specs = {}
        self.is_superadmin = False

    @property
    def reference(self):
        """Return the current grouped reference."""
        return self.data["reference"]

    @property
    def kind(self):
        """Return the catalog kind of the grouped reference."""
        return self.reference["kind"]

    @property
    def fields(self):
        """Return the uncommitted field values."""
        return self.data["technique_fields"]

    async def authorize(self):
        """Recheck the active review, including edits made outside this conversation."""
        if self.kind not in {"combat", "social"}:
            raise ApplicationValidationError(copy_text("technique_proposal.unavailable"))
        current = await self.services.moderation.get_review_card(
            telegram_id=self.telegram_id, request_id=self.data["request_id"]
        )
        if current.version != self.data["version"] or current.request.status != "pending":
            raise ConflictError(copy_text("review_catalogs.reference_matches.text_01"))
        actor = await self.services.identity.get_actor(telegram_id=self.telegram_id)
        self.is_superadmin = actor.is_superadmin
        self.specs = _specs(self.kind, self.is_superadmin)
        self.data["snapshot"] = current.snapshot

    async def start(self):
        """Start from the source or saved catalog proposal."""
        self.data["technique_fields"] = _initial_fields(self.reference, self.specs)
        await self.show_groups()

    def _prepared(self):
        """Keep permission flags explicit and compute effective costs without replacing overrides."""
        fields = deepcopy(self.fields)
        if not self.is_superadmin and "access_reviewed" in self.specs:
            fields["access_reviewed"] = False
        return fields

    def _display_fields(self):
        """Compute current costs while allowing an intermediate, incomplete draft."""
        fields = self._prepared()
        if self.kind == "combat":
            try:
                return normalize_combat_values(fields)
            except ValueError:
                # An intermediate classification may need another edit before preview.
                pass
        return fields

    async def _display(self, field, fields):
        """Describe one field through its visible reference name or draft owner."""
        spec = self.specs[field]
        value = fields.get(field)
        if field == "owner_character_id" and fields.get("owner_dossier"):
            return copy_text("technique_proposal.dossier_owner", name=self.data["snapshot"]["profile"]["name"])
        if field == "chakra_control_stat_id" and value is None and fields.get("chakra_control_name"):
            return fields["chakra_control_name"]
        if spec["type"] == "reference" and value is not None:
            kind = spec["reference_kind"]
            try:
                entry = await self.services.catalogs.get_entry(telegram_id=self.telegram_id, kind=kind, entry_id=value)
            except ApplicationValidationError:
                # The reference can become hidden or be removed after the last draft save.
                return copy_text("technique_proposal.hidden_reference")
            if kind == "chakra_control":
                return control_stat_label(entry) or entry["name"]
            return entry["name"]
        return display_value(spec, value)

    async def _screen(self, title, body, options, *, step=MENU):
        """Save a new revision and its offered controls before sending the screen."""
        self.data["technique_fields"] = self._prepared()
        return await choose_state(
            self.message, self.services, self.telegram_id, step, self.data, body, options, self.state, title=title
        )

    async def show_groups(self, issue=None):
        """Offer all applicable field groups and the final preview action."""
        self.data.pop("technique_preview", None)
        options = [
            (title, {"action": "group", "group": group})
            for group, title in GROUPS.items()
            if any(_group(field) == group for field in self.specs)
        ]
        options.extend(
            [
                (copy_text("technique_proposal.preview_action"), {"action": "preview"}),
                (copy_text("technique_proposal.back_match"), {"action": "back"}),
            ]
        )
        heading = TECHNIQUE_HEADINGS[self.kind]
        body = copy_text("technique_proposal.intro", name=self.fields.get("name", self.reference["reference"]))
        if issue:
            body += "\n\n" + issue
        if not self.is_superadmin:
            body += "\n\n" + copy_text("technique_proposal.restriction_notice")
        await self._screen(heading, body, options)

    async def show_group(self, group):
        """Display current values and edit buttons for one field group."""
        self.data.pop("technique_preview", None)
        fields = self._display_fields()
        options = []
        lines = []
        for field, spec in self.specs.items():
            if _group(field) != group:
                continue
            label = spec["label"]
            value = await self._display(field, fields)
            if not spec["readonly"]:
                options.append((label, {"action": "field", "field": field}))
            lines.append(f"{label}: {value}")
        options.append((copy_text("technique_proposal.back_card"), {"action": "groups"}))
        await self._screen(GROUPS[group], "\n".join(lines), options)

    def _editable(self, field):
        """Reject fields without an editor for this reviewer."""
        spec = self.specs.get(field)
        if spec is None or spec["readonly"]:
            raise ApplicationValidationError(copy_text("form_catalog_admin.show_field.text_02"))
        return spec

    def _fixed_choices(self, field, spec, offset):
        """List valid choices for enums and booleans, or the typed field hint."""
        if spec["type"] == "boolean":
            values = [(copy_text("fields.choices_for.text_01"), True), (copy_text("fields.choices_for.text_03"), False)]
            return values, False, copy_text("form_catalog_admin.show_field.text_12")
        choices = spec["choices"]
        if field == "technique_subtype":
            parent = self.fields.get("technique_type")
            choices = [
                choice
                for choice in choices
                if parent and (SUBTYPE_TYPES[choice["value"]] == parent or choice["value"] == "craft")
            ]
        if field == "attack_speed" and self.fields.get("technique_type") != "attack":
            choices = []
        options = [(choice["label"], choice["value"]) for choice in choices[offset : offset + PAGE_SIZE]]
        hint = {
            "decimal": copy_text("form_catalog_admin.show_field.text_13"),
            "enum": (
                copy_text("form_catalog_admin.show_field.text_12")
                if options
                else copy_text("technique_proposal.requires_type")
            ),
        }.get(spec["type"], copy_text("dialog.DossierEditor._prompt.text_06"))
        return options, len(choices) > offset + PAGE_SIZE, hint

    async def _reference_choices(self, kind, query, offset):
        """List only names permitted by the catalog service for this reviewer."""
        hint = copy_text("form_catalog_admin.show_field.text_16")
        if query is None:
            return [], False, hint
        entries = await self.services.catalogs.search_entries(
            telegram_id=self.telegram_id, kind=kind, limit=PAGE_SIZE + 1, offset=offset, query=query
        )
        if not entries:
            hint = copy_text("form_catalog_admin.reference_choices.text_03") + "\n" + hint
        return [(row["name"], row[REFERENCE_KEYS[kind]]) for row in entries[:PAGE_SIZE]], len(entries) > PAGE_SIZE, hint

    async def show_field(self, field, *, offset=0, query=None):
        """Offer enum values, scoped search results or a typed field prompt."""
        spec = self._editable(field)
        self.data["field"] = spec["path"]
        if spec["type"] == "reference":
            values, has_more, hint = await self._reference_choices(spec["reference_kind"], query, offset)
        else:
            values, has_more, hint = self._fixed_choices(field, spec, offset)
        options = [(excerpt(label, 62), {"action": "value", "value": value}) for label, value in values]
        for available, direction, page_label in (
            (offset > 0, -PAGE_SIZE, copy_text("form_catalog_admin.show_field.text_04")),
            (has_more, PAGE_SIZE, copy_text("form_catalog_admin.show_field.text_05")),
        ):
            if available:
                options.append(
                    (
                        page_label,
                        {"action": "field", "field": field, "offset": offset + direction, "query": query},
                    )
                )
        if spec["type"] == "reference" and query is None:
            options.append((copy_text("technique_proposal.browse"), {"action": "field", "field": field, "query": ""}))
        if field == "owner_character_id":
            options.append((copy_text("technique_proposal.assign_dossier_owner"), {"action": "owner_dossier"}))
        if spec["nullable"]:
            options.append((copy_text("form_catalog_admin.show_field.text_10"), {"action": "value", "value": None}))
        options.append(
            (copy_text("form_catalog_admin.show_field.text_11"), {"action": "group", "group": _group(field)})
        )
        current = await self._display(field, self._display_fields())
        body = copy_text("form_catalog_admin.show_field.text_03", value=current) + "\n" + hint
        step = MENU if spec["type"] in {"enum", "boolean"} else INPUT
        await self._screen(spec["label"], body, options, step=step)

    async def set_field(self, field, value):
        """Stage one edit and clear combat fields that no longer apply."""
        self._editable(field)
        self.fields[field] = value
        if field == "owner_character_id":
            self.fields["owner_dossier"] = False
        elif field == "chakra_control_stat_id":
            self.fields["chakra_control_name"] = None
        elif field == "technique_type":
            subtype = self.fields.get("technique_subtype")
            if value is None or (subtype != "craft" and SUBTYPE_TYPES.get(subtype) != value):
                self.fields["technique_subtype"] = None
            if value != "attack":
                self.fields["attack_speed"] = None
        await self.show_group(_group(field))

    async def show_preview(self):
        """Render the exact normalized definition offered for an explicit confirmation."""
        try:
            normalized = await self.services.catalogs.preview_technique_proposal(
                telegram_id=self.telegram_id,
                request_id=self.data["request_id"],
                path=self.reference["path"],
                expected_version=self.data["version"],
                metadata=self._prepared(),
            )
        except ConflictError:
            raise
        except ApplicationValidationError as exc:
            await self.show_groups(issue=exc.public_message)
            return
        self.data["technique_preview"] = normalized
        summary = []
        for group, title in GROUPS.items():
            fields = [field for field in self.specs if _group(field) == group]
            if fields:
                lines = [f"{self.specs[field]['label']}: {await self._display(field, normalized)}" for field in fields]
                summary.append(f"{title}\n" + "\n".join(lines))
        count = len(self.reference.get("paths") or [self.reference["path"]])
        summary.append(copy_text("technique_proposal.preview_footer", count=count))
        await self._screen(
            copy_text("technique_proposal.preview_title"),
            BlockText("", summary),
            [
                (copy_text("technique_proposal.confirm"), {"action": "confirm"}),
                (copy_text("technique_proposal.back_card"), {"action": "groups"}),
                (copy_text("technique_proposal.back_match"), {"action": "back"}),
            ],
        )

    async def confirm(self):
        """Submit only the revision's normalized preview to the review draft."""
        normalized = self.data.get("technique_preview")
        if not isinstance(normalized, dict) or (normalized.get("access_reviewed") and not self.is_superadmin):
            raise ApplicationValidationError(copy_text("technique_proposal.preview_required"))
        await confirm_reference(
            self.message, self.services, self.telegram_id, self.state, {"create_new": True, "metadata": normalized}
        )

    async def back(self):
        """Return to the same reference without saving unconfirmed fields."""
        data = {key: value for key, value in self.data.items() if not key.startswith("technique_") and key != "field"}
        await reference_matches(self.message, self.services, self.telegram_id, data, previous=self.state)


async def start_new_technique(message, services, telegram_id, state):
    """Open a technique proposal from the review's matched-reference screen."""
    editor = _TechniqueEditor(message, services, telegram_id, state)
    await editor.authorize()
    await editor.start()


async def choose_new_technique(message, services, telegram_id, state, value):
    """Handle a revision-bound choice on either field-editor step."""
    editor = _TechniqueEditor(message, services, telegram_id, state)
    await editor.authorize()
    match value["action"]:
        case "group":
            await editor.show_group(value["group"])
        case "field":
            await editor.show_field(value["field"], offset=value.get("offset", 0), query=value.get("query"))
        case "value":
            await editor.set_field(state.payload["field"].split(".", 1)[1], value["value"])
        case "owner_dossier":
            editor.fields["owner_character_id"] = None
            editor.fields["owner_dossier"] = True
            await editor.show_group("access")
        case "preview":
            await editor.show_preview()
        case "confirm":
            await editor.confirm()
        case "back":
            await editor.back()
        case "groups":
            await editor.show_groups()
        case _:
            raise ConflictError(copy_text("review_catalogs.reference_matches.text_02"))


async def message_new_technique(message, services, telegram_id, state, text):
    """Parse text and decimal fields or search within visible catalog references."""
    editor = _TechniqueEditor(message, services, telegram_id, state)
    await editor.authorize()
    field = state.payload["field"].split(".", 1)[1]
    spec = editor.specs[field]
    value = text.strip()
    if not value:
        raise ApplicationValidationError(copy_text("form_catalog_admin.message_catalog_value.text_01"))
    if spec["type"] == "reference":
        await editor.show_field(field, query=value)
        return
    if spec["type"] == "decimal":
        try:
            number = Decimal(value.replace(",", "."))
            if not number.is_finite() or number < 0:
                raise InvalidOperation
            value = str(number)
        except InvalidOperation as exc:
            raise ApplicationValidationError(copy_text("form_catalog_admin.message_catalog_value.text_01")) from exc
    elif spec["type"] != "text":
        raise ApplicationValidationError(copy_text("form_catalog_admin.show_field.text_02"))
    await editor.set_field(field, value)
