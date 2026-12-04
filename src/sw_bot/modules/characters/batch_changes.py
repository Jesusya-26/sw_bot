"""Compile all-or-nothing multiline input into existing reviewed dossier effects."""

from copy import deepcopy
from dataclasses import dataclass

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.operations import OperationFactory
from sw_bot.messages import text as copy_text
from sw_bot.modules.characters.batch_commands import (
    CATEGORIES,
    MAX_LINES,
    MAX_TEXT,
    infer_category,
    is_section_header,
    parse_command,
    section_category,
)
from sw_bot.modules.characters.batch_resolver import BatchResolver
from sw_bot.modules.inventory.changes_state import json_value
from sw_bot.modules.workflow.access import load_character_context
from sw_bot.modules.workflow.proposals import project_proposal


@dataclass(frozen=True)
class BatchIssue:
    """Point at an original source line; zero denotes whole-proposal validation."""

    line_number: int
    line: str
    message: str


@dataclass(frozen=True)
class BatchPreview:
    """Expose only a complete, valid set of new effects for explicit confirmation."""

    effects: tuple[dict, ...] = ()
    issues: tuple[BatchIssue, ...] = ()
    line_count: int = 0

    @property
    def is_valid(self) -> bool:
        """Report whether the batch can be submitted without correcting any source lines."""
        return bool(self.effects) and not self.issues


class BatchChangeService:
    """Resolve names under current access and reuse the normal atomic proposal projector."""

    def __init__(self, operations: OperationFactory):
        """Bind batch compilation to actor-scoped transactions and workflow validation."""
        self._operations = operations

    async def compile(
        self, *, telegram_id: int, character_id: int, category: str, text: str, existing_effects=None
    ) -> BatchPreview:
        """Read and validate the whole batch without changing accepted data or submitting requests."""
        if category not in CATEGORIES:
            raise ApplicationValidationError(copy_text("characters.batch_changes.BatchChangeService.compile.text_01"))
        async with self._operations.by_telegram_id(telegram_id) as operation:
            character = await load_character_context(operation.connection, operation.actor, character_id)
            if character["status"] != "active":
                raise ConflictError(copy_text("characters.batch_changes.BatchChangeService.compile.text_02"))
            if not isinstance(text, str) or len(text) > MAX_TEXT:
                return BatchPreview(issues=(BatchIssue(0, "", f"Отправьте до {MAX_TEXT} символов одним сообщением."),))
            lines = [(index, line.strip()) for index, line in enumerate(text.splitlines(), 1) if line.strip()]
            mixed = category == "mixed"
            line_count = sum(not mixed or not is_section_header(line) for _, line in lines)
            if not lines or line_count > MAX_LINES:
                return BatchPreview(
                    issues=(BatchIssue(0, "", f"Отправьте от 1 до {MAX_LINES} команд."),), line_count=line_count
                )
            existing = deepcopy(list(existing_effects or []))
            resolver = BatchResolver(operation.connection, character_id, operation.actor)
            try:
                if category in {"inventory", "mixed"}:
                    await resolver.prepare(existing)
            except ApplicationValidationError as exc:
                return BatchPreview(issues=(BatchIssue(0, "", exc.public_message),), line_count=line_count)
            effects, issues = [], []
            active_category = None
            for index, line in lines:
                try:
                    if mixed and is_section_header(line):
                        active_category = section_category(line)
                        continue
                    selected_category = (active_category or infer_category(line)) if mixed else category
                    command = parse_command(selected_category, index, line)
                    effects.extend(await resolver.resolve(selected_category, command))
                except ApplicationValidationError as exc:
                    issues.append(BatchIssue(index, line, exc.public_message))
            if issues:
                return BatchPreview(issues=tuple(issues), line_count=line_count)
            if not line_count:
                return BatchPreview(
                    issues=(BatchIssue(0, "", "После названия раздела добавьте хотя бы одну команду."),)
                )
            try:
                _, changes = await project_proposal(
                    operation.connection, operation.actor, character_id, [*existing, *effects]
                )
            except ApplicationValidationError as exc:
                return BatchPreview(issues=(BatchIssue(0, "", exc.public_message),), line_count=line_count)
            return BatchPreview(
                effects=tuple(json_value(change["effect"]) for change in changes[len(existing) :]),
                line_count=line_count,
            )
