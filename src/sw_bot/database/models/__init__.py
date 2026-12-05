"""Register every ORM model on the shared SQLAlchemy metadata."""

from sw_bot.database.models.atlas import AtlasBuildingPlacement, AtlasBuildingViewer
from sw_bot.database.models.attachments import Attachment
from sw_bot.database.models.auth import TelegramUser, VillageAdmin
from sw_bot.database.models.catalog_administration import CatalogChange, LineageCatalogOrigin
from sw_bot.database.models.catalog_imports import CatalogEntryOrigin, CatalogSourceDocument
from sw_bot.database.models.character_models import CharacterModel, CharacterModelUpload, CharacterModelUploadPart
from sw_bot.database.models.containment import (
    CharacterRemains,
    ContainedCharacter,
    InventoryIntegrityState,
    SealedItem,
    SealedTechnique,
)
from sw_bot.database.models.economy import WalletTransaction
from sw_bot.database.models.gameplay import (
    Battle,
    BattleParticipant,
    CharacterPost,
    Mission,
    MissionParticipant,
    Team,
    TeamMember,
)
from sw_bot.database.models.inventory import InventoryItem, ItemModification, ItemTemplate
from sw_bot.database.models.inventory_effects import RequestInventoryEffect
from sw_bot.database.models.inventory_instances import InstanceSealingProfile, ItemMountHost, ItemMountInstallation
from sw_bot.database.models.inventory_profiles import ContainerProfile, PuppetComponentProfile
from sw_bot.database.models.puppets import (
    DossierPuppet,
    DossierPuppetModule,
    PuppetAssembly,
    PuppetChakraCore,
    PuppetInstallation,
    PuppetPart,
)
from sw_bot.database.models.shinobi import (
    Character,
    CharacterBattleStatistic,
    CharacterClass,
    CharacterElement,
    CharacterFeature,
    CharacterMissionStatistic,
    CharacterReputation,
    CharacterStat,
    CharacterWallet,
    Clan,
    Element,
    FeatureDefinition,
    Rank,
    ShinobiClass,
    StatType,
)
from sw_bot.database.models.shinobipass import (
    DossierAppearance,
    ShinobipassAction,
    ShinobipassContent,
    ShinobipassMembership,
)
from sw_bot.database.models.techniques import (
    CharacterCombatTechnique,
    CharacterSocialTechnique,
    CombatTechnique,
    CombatTechniqueImport,
    SocialTechnique,
)
from sw_bot.database.models.village_content import VillageDocument
from sw_bot.database.models.village_management import BuildingStaff, OrganizationMember, VillageChange
from sw_bot.database.models.villages import (
    BuildingType,
    Village,
    VillageAwareness,
    VillageBudgetTransaction,
    VillageBuilding,
    VillageMissionStatistic,
)
from sw_bot.database.models.workflow import (
    BattleRequestDetail,
    BattleRequestParticipant,
    BuildingRequestDetail,
    CharacterProfileRequestDetail,
    CharacterRegistrationRequestDetail,
    CombatTechniqueRequestDetail,
    InventoryRequestDetail,
    InventoryRequestItem,
    MissionRequestDetail,
    MissionRequestParticipant,
    PostRequestDetail,
    Request,
    RequestAwarenessEffect,
    RequestClassEffect,
    RequestElementEffect,
    RequestFeatureEffect,
    RequestReputationEffect,
    RequestStatEffect,
    RequestStatisticsEffect,
    RequestTechniqueEffect,
    RequestVillageBudgetEffect,
    RequestWalletEffect,
    SocialTechniqueRequestDetail,
    TeamRequestDetail,
    TeamRequestMember,
)
from sw_bot.database.models.workflow_support import (
    ApprovedDossier,
    DossierImport,
    DossierImportSource,
    DossierSource,
    NotificationOutbox,
    RequestPayload,
    WorkflowDraft,
)

__all__ = [name for name in globals() if not name.startswith("_")]
