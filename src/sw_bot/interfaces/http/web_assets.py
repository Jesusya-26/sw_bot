"""Serve Mini App page templates and public assets from the packaged web directory."""

from html import escape
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from sw_bot import __version__
from sw_bot.interfaces.documents.dossier import FONT_DIRECTORY
from sw_bot.interfaces.http.web_http import PRIVATE

router = APIRouter(prefix="/app", include_in_schema=False)
WEB = Path(__file__).with_name("web")
# Exact style block in the pinned Model Viewer bundle, including its shadow DOM layout.
MODEL_VIEWER_STYLE = "'sha256-PXtZZkJMMyc18o/DN1ZEFOJ2qEGq95IQbVaJFMOXOb0='"
ASSET_TYPES = {
    "dossier.css": "text/css",
    "dossier.js": "text/javascript",
    "telegram.js": "text/javascript",
    "app-confirmation.js": "text/javascript",
    "app-confirmation.css": "text/css",
    "app-file-picker.js": "text/javascript",
    "app-file-picker.css": "text/css",
    "draft-navigation.js": "text/javascript",
    "shinobi-way-logo.svg": "image/svg+xml",
    "admin.css": "text/css",
    "admin.js": "text/javascript",
    "admin-workspace-form.js": "text/javascript",
    "admin-attachments.js": "text/javascript",
    "admin-character-status.js": "text/javascript",
    "admin-character-status.css": "text/css",
    "admin-character-development.js": "text/javascript",
    "admin-mission-operations.js": "text/javascript",
    "admin-pass-content.js": "text/javascript",
    "admin-pass-content.css": "text/css",
    "admin-users.js": "text/javascript",
    "admin-users.css": "text/css",
    "admin-village-manage.js": "text/javascript",
    "admin-village-manage.css": "text/css",
    "admin-requests.css": "text/css",
    "admin-requests.js": "text/javascript",
    "admin-catalog.css": "text/css",
    "admin-catalog.js": "text/javascript",
    "admin-feature-catalog.js": "text/javascript",
    "admin-catalog-import.css": "text/css",
    "admin-catalog-import.js": "text/javascript",
    "player.css": "text/css",
    "player.js": "text/javascript",
    "player-account.js": "text/javascript",
    "player-catalog.js": "text/javascript",
    "village-browser.js": "text/javascript",
    "village-map-location.js": "text/javascript",
    "village-browser.css": "text/css",
    "workspace-switch.js": "text/javascript",
    "workspace-switch.css": "text/css",
    "player-dossier-view.css": "text/css",
    "player-dossier-view.js": "text/javascript",
    "player-dossier-work.js": "text/javascript",
    "player-puppets.js": "text/javascript",
    "player-section-editor.js": "text/javascript",
    "player-ui.js": "text/javascript",
    "player-forms.js": "text/javascript",
    "review-notifications.js": "text/javascript",
    "player-requests.js": "text/javascript",
    "player-gallery.js": "text/javascript",
    "character-model-view.js": "text/javascript",
    "character-model-podium.js": "text/javascript",
    "village-landscapes.jpg": "image/jpeg",
    "character-model-view.css": "text/css",
    "model-viewer-4.4.0.min.js": "text/javascript",
    "meshopt-decoder-1.0.1.js": "text/javascript",
    "admin-models.js": "text/javascript",
    "admin-models.css": "text/css",
    "world-map.css": "text/css",
    "world-map.js": "text/javascript",
    "world-map-buildings.js": "text/javascript",
    "world-map-rules.js": "text/javascript",
    "world-map-rules.css": "text/css",
    "world-map-geometry.js": "text/javascript",
    "world-map-2d.js": "text/javascript",
    "world-map-3d.js": "text/javascript",
    "world-map-3d-buildings.js": "text/javascript",
    "three-atlas-0.187.0.min.js": "text/javascript",
    "three-license.txt": "text/plain",
}
FONTS = {"GolosText-Variable.ttf", "Manrope-Variable.ttf", "NotoSerif-Regular.ttf", "NotoSerif-Bold.ttf"}


def mini_app_page(filename: str, *, model_viewer: bool = False) -> HTMLResponse:
    """Return a data-free shell and its Content Security Policy.

    Model Viewer pages additionally need WebAssembly, blob connections, and the
    exact style hash from the pinned runtime. Other pages use the stricter policy.
    """
    connect = "'self' blob:" if model_viewer else "'self'"
    wasm = " 'wasm-unsafe-eval'" if model_viewer else ""
    style = f"'self' {MODEL_VIEWER_STYLE}" if model_viewer else "'self'"
    policy = (
        f"default-src 'none'; script-src 'self' https://telegram.org{wasm}; style-src {style}; "
        f"img-src 'self' blob:; font-src 'self'; connect-src {connect}; "
        "frame-ancestors https://web.telegram.org; base-uri 'none'; form-action 'none'"
    )
    markup = (WEB / filename).read_text(encoding="utf-8")
    return HTMLResponse(
        markup.replace("{{bot_version}}", escape(__version__)),
        headers={**PRIVATE, "Content-Security-Policy": policy, "Referrer-Policy": "no-referrer"},
    )


@router.get("/assets/{name}")
async def app_asset(name: str) -> FileResponse:
    """Serve a declared public resource with its MIME type and cache policy.

    Keep page templates, source files, and private application data outside the
    asset route. Fonts come from the document renderer's packaged font directory.
    """
    if name in FONTS:
        return FileResponse(FONT_DIRECTORY / name, media_type="font/ttf", headers=PRIVATE)
    if name not in ASSET_TYPES:
        raise HTTPException(404, "Файл приложения не найден. Открой раздел заново.", headers=PRIVATE)
    return FileResponse(WEB / name, media_type=ASSET_TYPES[name], headers=PRIVATE)
