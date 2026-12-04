"""Read a player's activity from their own playable and archived characters."""

from collections import Counter, defaultdict

import sqlalchemy as sa
from sqlalchemy.sql.functions import count

from sw_bot.application.errors import CharacterNotFoundError
from sw_bot.database import models as db
from sw_bot.modules.workflow.contracts import POST_PURPOSES

CHARACTER_STATUSES = ("active", "dead", "archived")
POST_STATUSES = ("approved", "pending", "rejected", "cancelled")
PAGE_SIZE = 12


class PlayerStatistics:
    """Project personal totals and linked records without widening the player's scope for staff."""

    def __init__(self, connection, user_id: int, character_id: int | None):
        """Use the same ownership restriction across counters and linked records."""
        self._connection = connection
        self._user_id = user_id
        self._character_id = character_id
        character = db.Character
        self._owned = sa.select(character.character_id, character.name, character.status).where(
            character.user_id == user_id, character.status.in_(CHARACTER_STATUSES)
        )
        scope = self._owned
        if character_id is not None:
            scope = scope.where(character.character_id == character_id)
        self._scope = scope.subquery()

    async def summary(self):
        """Return the selector and activity counts at the requested scope."""
        character = db.Character
        characters = await self._rows(
            self._owned.order_by((character.status == "active").desc(), character.character_id.desc())
        )
        if self._character_id is not None and not any(row["character_id"] == self._character_id for row in characters):
            raise CharacterNotFoundError(self._character_id)
        return {
            "characters": characters,
            "posts": await self._post_counts(),
            "battles": await self._battle_counts(),
            "missions": await self._mission_counts(),
        }

    async def history(self, kind: str, offset: int):
        """Page through private linked entries, including records without legacy counters."""
        if self._character_id is not None and not await self._rows(sa.select(self._scope.c.character_id)):
            raise CharacterNotFoundError(self._character_id)
        rows = {"posts": self._posts, "battles": self._battles, "missions": self._missions}[kind]().subquery()
        page = await self._rows(
            sa.select(rows, self._scope.c.name.label("character_name"))
            .join(self._scope, self._scope.c.character_id == rows.c.character_id)
            .order_by(
                rows.c.date.desc().nulls_last(),
                rows.c.entry_id.desc(),
                rows.c.character_id.desc(),
                rows.c.status,
                rows.c.url,
            )
            .offset(offset)
            .limit(PAGE_SIZE + 1)
        )
        for row in page:
            row.pop("entry_id")
            row.pop("character_id")
            if kind == "posts":
                row["purpose"] = POST_PURPOSES.get(row["purpose"])
        return {"items": page[:PAGE_SIZE], "next_offset": offset + PAGE_SIZE if len(page) > PAGE_SIZE else None}

    async def _rows(self, statement):
        """Materialize only the selected fields from the caller's transaction."""
        return [dict(row) for row in (await self._connection.execute(statement)).mappings()]

    def _posts(self):
        """Combine the post ledger and undecided or unsuccessful submissions without counting approvals twice."""
        post, request, detail, payload = db.CharacterPost, db.Request, db.PostRequestDetail, db.RequestPayload
        purpose = payload.snapshot["post_purpose"].as_string().label("purpose")
        urls = self._post_submission_urls(payload.snapshot["post_urls"])
        ledger = (
            sa.select(
                post.post_id.label("entry_id"),
                post.character_id,
                sa.cast(post.post_type, sa.String).label("post_type"),
                post.url,
                post.posted_at.label("date"),
                sa.cast(post.status, sa.String).label("status"),
                purpose,
            )
            .outerjoin(payload, payload.request_id == post.source_request_id)
            .where(post.character_id.in_(sa.select(self._scope.c.character_id)))
        )
        submissions = (
            sa.select(
                request.request_id.label("entry_id"),
                request.subject_character_id.label("character_id"),
                sa.func.coalesce(sa.cast(detail.post_type, sa.String), payload.snapshot["post_type"].as_string()).label(
                    "post_type"
                ),
                sa.func.coalesce(urls.c.value, detail.url).label("url"),
                sa.func.coalesce(detail.posted_at, request.submitted_at).label("date"),
                sa.cast(request.status, sa.String).label("status"),
                purpose,
            )
            .select_from(request)
            .outerjoin(detail, request.request_id == detail.request_id)
            .outerjoin(payload, payload.request_id == request.request_id)
            .outerjoin(urls, sa.true())
            .where(
                request.request_type.in_(("post", "manual_adjustment")),
                request.status != "approved",
                request.submitter_user_id == self._user_id,
                request.subject_character_id.in_(sa.select(self._scope.c.character_id)),
                sa.func.coalesce(urls.c.value, detail.url).is_not(None),
            )
        )
        return sa.union_all(ledger, submissions)

    def _post_submission_urls(self, value):
        """Expand a batch into its individual links, leaving the typed legacy URL as fallback."""
        if self._connection.dialect.name == "sqlite":
            entries = sa.func.json_each(sa.case((sa.func.json_type(value) == "array", value)))
        else:
            entries = sa.func.jsonb_array_elements_text(sa.case((sa.func.jsonb_typeof(value) == "array", value)))
        return entries.table_valued("value")

    def _battles(self):
        """Read a character's own result without selecting other battle participants."""
        battle, participant = db.Battle, db.BattleParticipant
        return (
            sa.select(
                battle.battle_id.label("entry_id"),
                participant.character_id,
                battle.title,
                battle.status,
                battle.happened_at.label("date"),
                battle.external_url.label("url"),
                participant.result,
            )
            .join(battle, battle.battle_id == participant.battle_id)
            .where(participant.character_id.in_(sa.select(self._scope.c.character_id)))
        )

    def _missions(self):
        """Read the character's missions and their own outcome and reward."""
        mission, participant = db.Mission, db.MissionParticipant
        return (
            sa.select(
                mission.mission_id.label("entry_id"),
                participant.character_id,
                mission.title,
                mission.status,
                sa.func.coalesce(mission.completed_at, mission.started_at, mission.created_at).label("date"),
                mission.external_url.label("url"),
                mission.mission_rank.label("rank"),
                participant.result,
                participant.reward_ryo,
            )
            .join(mission, mission.mission_id == participant.mission_id)
            .where(participant.character_id.in_(sa.select(self._scope.c.character_id)))
        )

    async def _post_counts(self):
        """Keep every review state distinct, including states with zero records."""
        posts = self._posts().subquery()
        rows = await self._rows(sa.select(posts.c.status, count().label("total")).group_by(posts.c.status))
        return {**dict.fromkeys(POST_STATUSES, 0), **{row["status"]: row["total"] for row in rows}}

    async def _battle_counts(self):
        """Combine saved counters with finished battles that have a participant record."""
        model = db.CharacterBattleStatistic
        stored = sa.select(
            model.character_id, model.wins.label("win"), model.losses.label("loss"), model.draws.label("draw")
        ).where(model.character_id.in_(sa.select(self._scope.c.character_id)))
        outcomes = await self._outcomes(self._battles().subquery(), stored, ("completed",))
        return {**dict.fromkeys(("win", "loss", "draw", "unknown"), 0), **outcomes[None]}

    async def _mission_counts(self):
        """Combine mission counts and finished participant records per rank."""
        model = db.CharacterMissionStatistic
        stored = sa.select(
            model.character_id,
            model.mission_rank.label("rank"),
            model.success_count.label("success"),
            model.failure_count.label("failure"),
        ).where(model.character_id.in_(sa.select(self._scope.c.character_id)))
        outcomes = await self._outcomes(self._missions().subquery(), stored, ("completed", "failed"))
        return {
            rank: {**dict.fromkeys(("success", "failure"), 0), **outcomes[rank]}
            for rank in ("D", "C", "B", "A", "S")
            if rank in outcomes
        }

    async def _outcomes(self, events, stored, statuses):
        """Use each existing counter once and fall back to linked results when it is missing."""
        dimensions = [events.c.character_id, events.c.result]
        if "rank" in events.c:
            dimensions.append(events.c.rank)
        counts = await self._rows(
            sa.select(*dimensions, count().label("total")).where(events.c.status.in_(statuses)).group_by(*dimensions)
        )
        totals = {(row["character_id"], row.get("rank"), row["result"]): row["total"] for row in counts}
        _apply_stored_counts(totals, await self._rows(stored))
        grouped = defaultdict(Counter)
        for (_, group, result), total in totals.items():
            grouped[group][result] += total
        return grouped


def _apply_stored_counts(totals, rows):
    """Use stored counters as a lower bound without counting linked results twice."""
    for row in rows:
        character_id, rank = row.pop("character_id"), row.pop("rank", None)
        for result, value in row.items():
            if value is not None:
                key = (character_id, rank, result)
                totals[key] = max(totals.get(key, 0), value)
