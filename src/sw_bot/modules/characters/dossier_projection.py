"""Load independent dossier sections after the caller has authorized character access."""

from collections import defaultdict
from functools import partial

from sqlalchemy import or_, select

from sw_bot.database import models as db
from sw_bot.modules.catalogs.technique_access import visibility as technique_visibility
from sw_bot.modules.catalogs.technique_views import linked_combat_view

from .equipment_stats import load_worn_items, project_equipped_stats
from .hidden_mechanics import public_definition, visible_mechanics
from .inherited_features import project_inherited_features
from .inventory_view import load_inventory


class DossierProjection:  # pylint: disable=too-few-public-methods
    """Assemble requested sections using one connection and reuse their shared inputs."""

    def __init__(self, connection, actor, character):
        """Bind the authorized subject and keep cached rows local to this read."""
        self.connection = connection
        self.actor = actor
        self.character = character
        self.character_id = character["character_id"]
        self._element_rows = None
        self._inventory_rows = None

    async def build(self, sections: tuple[str, ...] | None) -> dict:
        """Return just the requested sections, or the complete view for exports."""
        include_inventory = sections is None or "inventory" in sections
        loaders = {
            "profile": self._profile,
            "stats": partial(self._stats, include_inventory=include_inventory),
            "development": self._development,
            "features": self._features,
            "reputation": self._reputation,
            "techniques": self._techniques,
            "inventory": self._inventory,
            "wallet": self._wallet,
            "statistics": self._statistics,
        }
        requested = tuple(loaders) if sections is None else tuple(dict.fromkeys(sections))
        if set(requested) - loaders.keys():
            raise ValueError("Unknown dossier section")
        return {section: await loaders[section]() for section in requested}

    async def _rows(self, statement):
        """Materialize SQL mappings as independently editable projection rows."""
        return [dict(row) for row in (await self.connection.execute(statement)).mappings()]

    async def _profile(self):
        """Expose the character profile with catalog labels and no account identifier."""
        return {key: value for key, value in self.character.items() if key != "user_id"}

    async def _stats(self, *, include_inventory: bool):
        """Project temporary modifiers from the actual equipped items."""
        stats = await self._rows(
            select(db.CharacterStat, db.StatType.name, db.StatType.code, db.StatType.kind)
            .join(db.StatType)
            .where(db.CharacterStat.character_id == self.character_id)
            .order_by(db.StatType.sort_order)
        )
        worn = (
            await self._inventory() if include_inventory else await load_worn_items(self.connection, self.character_id)
        )
        return await project_equipped_stats(self.connection, stats, worn, character_id=self.character_id)

    async def _elements(self):
        """Read membership and stage data once for development and inherited features."""
        if self._element_rows is None:
            self._element_rows = await self._rows(
                select(
                    db.CharacterElement,
                    db.Element.name,
                    db.Element.code,
                    db.Element.kind,
                    db.Element.is_dojutsu,
                    db.Element.stages,
                    db.Element.bonuses,
                    db.Element.hidden_mechanics,
                    db.Element.abilities,
                    db.Element.source_url,
                    db.Element.source_sha256,
                )
                .join(db.Element)
                .where(db.CharacterElement.character_id == self.character_id)
                .order_by(db.Element.element_id)
            )
        return self._element_rows

    async def _development(self):
        """Return named classes, basic elements and genomes with their recorded stages."""
        classes = await self._rows(
            select(db.CharacterClass, db.ShinobiClass.name)
            .join(db.ShinobiClass)
            .where(db.CharacterClass.character_id == self.character_id)
            .order_by(db.CharacterClass.character_class_id)
        )
        elements, genomes = [], []
        feature_fields = {"abilities", "bonuses", "hidden_mechanics", "source_url", "source_sha256"}
        for source in await self._elements():
            element = {key: value for key, value in source.items() if key not in feature_fields}
            stage = next(
                (stage for stage in element.get("stages") or [] if stage.get("code") == element.get("stage_code")),
                None,
            )
            element["stage_name"] = stage.get("name") if stage else None
            group = genomes if element.get("kind") == "kekkei_genkai" or element.get("is_dojutsu") else elements
            group.append(element)
        return {"classes": classes, "elements": elements, "genomes": genomes}

    async def _features(self):
        """Combine current personal features with inherited abilities."""
        features = await self._rows(
            select(db.CharacterFeature).where(
                db.CharacterFeature.character_id == self.character_id, db.CharacterFeature.is_active.is_(True)
            )
        )
        clan = None
        if self.character["clan_id"] is not None:
            clan = (
                (await self.connection.execute(select(db.Clan).where(db.Clan.clan_id == self.character["clan_id"])))
                .mappings()
                .one_or_none()
            )

        async def authorized(kind, definition):
            return {
                **public_definition(definition),
                "hidden_mechanics": await visible_mechanics(self.connection, self.actor, kind, definition),
            }

        clan = await authorized("clan", clan) if clan is not None else None
        elements = [await authorized("element", element) for element in await self._elements()]
        features.extend(project_inherited_features(clan, elements))
        return features

    async def _reputation(self):
        """Read the subject's reputation by village with display names."""
        return await self._rows(
            select(db.CharacterReputation, db.Village.name)
            .join(db.Village)
            .where(db.CharacterReputation.character_id == self.character_id)
            .order_by(db.Village.name, db.Village.village_id)
        )

    async def _techniques(self):
        """Apply the actor's catalog visibility to both kinds of linked techniques."""
        combat = await self._rows(
            select(db.CharacterCombatTechnique, db.CombatTechnique, db.StatType.name.label("chakra_control_name"))
            .select_from(db.CharacterCombatTechnique)
            .join(
                db.CombatTechnique,
                db.CombatTechnique.combat_technique_id == db.CharacterCombatTechnique.combat_technique_id,
            )
            .outerjoin(db.StatType, db.StatType.stat_type_id == db.CombatTechnique.chakra_control_stat_id)
            .where(
                db.CharacterCombatTechnique.character_id == self.character_id,
                await technique_visibility(self.connection, self.actor),
            )
        )
        social = await self._rows(
            select(db.CharacterSocialTechnique, db.SocialTechnique)
            .join(db.SocialTechnique)
            .where(
                db.CharacterSocialTechnique.character_id == self.character_id,
                await technique_visibility(self.connection, self.actor, kind="social"),
            )
        )
        return {"combat": [linked_combat_view(technique) for technique in combat], "social": social}

    async def _inventory(self):
        """Load owned items and their containment, installation and sealing details."""
        if self._inventory_rows is None:
            self._inventory_rows = await load_inventory(self.connection, self.character_id)
        return self._inventory_rows

    async def _wallet(self):
        """Preserve a missing balance as null instead of treating it as zero."""
        row = (
            (
                await self.connection.execute(
                    select(db.CharacterWallet.balance_ryo, db.CharacterWallet.storage_balance_ryo).where(
                        db.CharacterWallet.character_id == self.character_id
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
        return dict(row) if row is not None else {"balance_ryo": None, "storage_balance_ryo": None}

    async def _statistics(self):
        """Read recorded battle, mission and active team history for the subject."""
        battles = await self._rows(
            select(db.CharacterBattleStatistic).where(db.CharacterBattleStatistic.character_id == self.character_id)
        )
        missions = await self._rows(
            select(db.CharacterMissionStatistic).where(db.CharacterMissionStatistic.character_id == self.character_id)
        )
        return {"battles": battles, "missions": missions, "teams": await self._teams()}

    async def _teams(self):
        """Read visible names and roles of active teammates without including their dossiers."""
        teams = await self._rows(
            select(db.Team.team_id, db.Team.name, db.TeamMember.role)
            .join(db.TeamMember, db.TeamMember.team_id == db.Team.team_id)
            .where(db.TeamMember.character_id == self.character_id, db.Team.status == "active")
            .order_by(db.Team.team_id)
        )
        if not teams:
            return []
        teammates = await self._rows(
            select(db.TeamMember.team_id, db.Character.name, db.TeamMember.role)
            .join(db.Team, db.Team.team_id == db.TeamMember.team_id)
            .join(db.Character, db.Character.character_id == db.TeamMember.character_id)
            .where(
                db.TeamMember.team_id.in_([team["team_id"] for team in teams]),
                db.Character.character_id != self.character_id,
                db.Character.status == "active",
                or_(db.Team.village_id.is_(None), db.Character.village_id == db.Team.village_id),
            )
            .order_by(db.Character.name, db.Character.character_id)
        )
        members = defaultdict(list)
        for teammate in teammates:
            members[teammate.pop("team_id")].append(teammate)
        for team in teams:
            roster = members.get(team.pop("team_id"))
            if roster:
                team["members"] = roster
        return teams
