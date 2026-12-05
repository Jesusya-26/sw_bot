"""Compose transport-independent services around the process database manager."""

from dataclasses import dataclass

from sw_bot.application.operations import OperationFactory
from sw_bot.application.ports.documents import DocumentStore
from sw_bot.application.ports.exports import ExportCache
from sw_bot.database.manager import PostgresConnectionManager
from sw_bot.interfaces.documents.dossier import DossierExportRenderer
from sw_bot.interfaces.documents.village import VillageExportRenderer
from sw_bot.modules.administration.service import AdministrationService
from sw_bot.modules.attachments.service import AttachmentService
from sw_bot.modules.catalogs.admin_service import CatalogAdministrationService
from sw_bot.modules.catalogs.service import CatalogService
from sw_bot.modules.characters.batch_changes import BatchChangeService
from sw_bot.modules.characters.exports import DossierExportService
from sw_bot.modules.characters.models_3d import CharacterModelService
from sw_bot.modules.characters.player_drafts import PlayerProfileDraftService
from sw_bot.modules.characters.queries import CharacterReadService
from sw_bot.modules.characters.service import CharacterService
from sw_bot.modules.conversations.service import ConversationService
from sw_bot.modules.dossiers.service import DossierImportService
from sw_bot.modules.economy.wallet_transfers import WalletTransfers
from sw_bot.modules.identity.service import IdentityService
from sw_bot.modules.inventory.dossier_puppets import DossierPuppets
from sw_bot.modules.inventory.service import InventoryChangeService
from sw_bot.modules.missions.service import MissionService
from sw_bot.modules.notifications.service import NotificationService
from sw_bot.modules.registration.service import RegistrationService
from sw_bot.modules.shinobipass.service import ShinobipassService
from sw_bot.modules.villages.administration import VillageAdministrationService
from sw_bot.modules.villages.exports import VillageExportService
from sw_bot.modules.villages.service import VillageService
from sw_bot.modules.workflow.dossier_changes import DossierChangeService
from sw_bot.modules.workflow.service import WorkflowService
from sw_bot.modules.world_map.service import WorldMapService


@dataclass(frozen=True)
class ApplicationServices:
    # pylint: disable=too-many-instance-attributes
    """Hold the process-wide use cases and expose shared workflows under their existing caller-facing names."""
    identity: IdentityService
    characters: CharacterService
    character_queries: CharacterReadService
    dossiers: DossierImportService
    workflow: WorkflowService
    catalogs: CatalogService
    catalog_admin: CatalogAdministrationService
    villages: VillageService
    village_admin: VillageAdministrationService
    administration: AdministrationService
    conversations: ConversationService
    notifications: NotificationService
    documents: DocumentStore
    dossier_exports: DossierExportService
    dossier_changes: DossierChangeService
    missions: MissionService
    inventory_changes: InventoryChangeService
    dossier_puppets: DossierPuppets
    attachments: AttachmentService
    batch_changes: BatchChangeService
    registration: RegistrationService
    village_exports: VillageExportService
    shinobipass: ShinobipassService
    player_drafts: PlayerProfileDraftService
    character_models: CharacterModelService
    world_map: WorldMapService
    wallet_transfers: WalletTransfers

    @property
    def requests(self) -> WorkflowService:
        """Expose the common workflow through the request interface."""
        return self.workflow

    @property
    def moderation(self) -> WorkflowService:
        """Expose request review and decision operations through the common workflow."""
        return self.workflow

    @property
    def posts(self) -> WorkflowService:
        """Expose post submission and reads through the common workflow."""
        return self.workflow

    @property
    def economy(self) -> CharacterReadService:
        """Expose character wallet and balance reads through the character query service."""
        return self.character_queries


def _normalize_target_export(text, sections):
    """Load the Telegram export formatting only when comparing a printable dossier."""
    from sw_bot.interfaces.documents.target_dossier import normalize_export  # pylint: disable=import-outside-toplevel

    return normalize_export(text, sections)


def create_services(
    connection_manager: PostgresConnectionManager, *, documents: DocumentStore, export_cache: ExportCache | None = None
) -> ApplicationServices:
    """Compose use cases with dependencies owned and closed by their process runtime."""
    operations = OperationFactory(connection_manager)
    workflow = WorkflowService(operations)
    character_queries = CharacterReadService(operations)
    villages = VillageService(operations)
    return ApplicationServices(
        identity=IdentityService(operations),
        characters=CharacterService(operations),
        character_queries=character_queries,
        dossiers=DossierImportService(operations, documents),
        workflow=workflow,
        catalogs=CatalogService(operations, workflow),
        catalog_admin=CatalogAdministrationService(operations),
        villages=villages,
        village_admin=VillageAdministrationService(operations),
        administration=AdministrationService(operations),
        conversations=ConversationService(operations),
        notifications=NotificationService(connection_manager),
        documents=documents,
        dossier_exports=DossierExportService(character_queries, export_cache, DossierExportRenderer()),
        dossier_changes=DossierChangeService(operations, normalize_export=_normalize_target_export),
        missions=MissionService(operations),
        inventory_changes=InventoryChangeService(operations),
        dossier_puppets=DossierPuppets(operations),
        attachments=AttachmentService(operations, documents),
        batch_changes=BatchChangeService(operations),
        registration=RegistrationService(operations),
        village_exports=VillageExportService(villages, VillageExportRenderer()),
        shinobipass=ShinobipassService(operations),
        player_drafts=PlayerProfileDraftService(operations),
        character_models=CharacterModelService(operations, documents),
        world_map=WorldMapService(operations),
        wallet_transfers=WalletTransfers(operations),
    )
