"""Mount the Mini App feature routers and give each app its own admin workspace."""

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError

from sw_bot.interfaces.http.admin_attachments import router as admin_attachments_router
from sw_bot.interfaces.http.admin_catalog import router as admin_catalog_router
from sw_bot.interfaces.http.admin_catalog_import import router as admin_catalog_import_router
from sw_bot.interfaces.http.admin_character_development import router as admin_character_development_router
from sw_bot.interfaces.http.admin_missions import router as admin_missions_router
from sw_bot.interfaces.http.admin_pass_content import router as admin_pass_content_router
from sw_bot.interfaces.http.admin_requests import router as admin_requests_router
from sw_bot.interfaces.http.admin_users import router as admin_users_router
from sw_bot.interfaces.http.admin_village_manage import router as admin_village_manage_router
from sw_bot.interfaces.http.admin_workspace import AdminWorkspace
from sw_bot.interfaces.http.admin_workspace import router as admin_workspace_router
from sw_bot.interfaces.http.character_models import router as character_models_router
from sw_bot.interfaces.http.dossier_editor import router as dossier_editor_router
from sw_bot.interfaces.http.player_access import router as player_access_router
from sw_bot.interfaces.http.player_catalog import router as player_catalog_router
from sw_bot.interfaces.http.player_dossier import router as player_dossier_router
from sw_bot.interfaces.http.player_drafts import router as player_drafts_router
from sw_bot.interfaces.http.player_requests import router as player_requests_router
from sw_bot.interfaces.http.player_sections import router as player_sections_router
from sw_bot.interfaces.http.village_workspace import router as village_workspace_router
from sw_bot.interfaces.http.web_assets import router as web_assets_router
from sw_bot.interfaces.http.web_http import mini_app_validation_error
from sw_bot.interfaces.http.web_session import router as web_session_router
from sw_bot.interfaces.http.world_map import router as world_map_router

MINI_APP_ROUTERS = (
    dossier_editor_router,
    web_assets_router,
    web_session_router,
    admin_workspace_router,
    admin_attachments_router,
    character_models_router,
    admin_catalog_router,
    admin_catalog_import_router,
    admin_character_development_router,
    admin_missions_router,
    admin_requests_router,
    admin_pass_content_router,
    admin_users_router,
    admin_village_manage_router,
    player_access_router,
    player_catalog_router,
    player_dossier_router,
    player_drafts_router,
    player_requests_router,
    player_sections_router,
    village_workspace_router,
    world_map_router,
)


def bind_mini_app(application: FastAPI) -> None:
    """Install routes, validation copy and isolated admin navigation state.

    Preserve the application's feature router order. Each app keeps its own
    workspace instance so browser navigation state is isolated.
    """
    application.add_exception_handler(RequestValidationError, mini_app_validation_error)
    for router in MINI_APP_ROUTERS:
        application.include_router(router)
    application.state.admin_workspace = AdminWorkspace()
