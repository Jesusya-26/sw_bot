"""FastAPI application initialization is performed here."""

import os
from contextlib import asynccontextmanager
from typing import NoReturn

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from starlette.exceptions import HTTPException

from sw_bot.bootstrap.runtime import create_runtime, runtime_lifespan
from sw_bot.config import SWAPIConfig
from sw_bot.interfaces.http.dependencies import connection_manager_dep, logger_dep, metrics_dep
from sw_bot.interfaces.http.exceptions.mapper import ExceptionMapper
from sw_bot.interfaces.http.exceptions.registration import register_exceptions
from sw_bot.interfaces.http.middlewares.exception_handler import ExceptionHandlerMiddleware, HandlerNotFoundError
from sw_bot.interfaces.http.middlewares.observability import ObservabilityMiddleware
from sw_bot.interfaces.http.observability.metrics import setup_metrics
from sw_bot.interfaces.http.observability.utils import URLsMapper
from sw_bot.interfaces.http.routers import list_of_routers
from sw_bot.interfaces.http.web_http import is_mini_app_path
from sw_bot.version import LAST_UPDATE, VERSION


def bind_routes(application: FastAPI) -> None:
    """Include router definitions without mutating shared router state."""
    for router in list_of_routers:
        application.include_router(router)


def create_app(config: SWAPIConfig | None = None, prefix: str = "/api") -> FastAPI:
    """Compose the API and Mini App routers around a single application runtime.

    Construct routing, error handling, telemetry and CORS from the supplied
    configuration. External resources start when the app lifespan begins.
    """

    # Import the Mini App presentation only when constructing a web process.
    from sw_bot.interfaces.http.mini_app_routes import bind_mini_app  # pylint: disable=import-outside-toplevel

    app_config = config or SWAPIConfig.from_file(os.environ.get("CONFIG_PATH", "config.yaml"))

    description = "This is an API for Shinobi Way TRPG."

    application = FastAPI(
        title="Shinobi Way API",
        description=description,
        docs_url=None,
        openapi_url=f"{prefix}/openapi",
        version=f"{VERSION} ({LAST_UPDATE})",
        terms_of_service="http://swagger.io/terms/",
        license_info={"name": "Apache 2.0", "url": "http://www.apache.org/licenses/LICENSE-2.0.html"},
        lifespan=lifespan,
    )
    bind_routes(application)
    bind_mini_app(application)

    @application.get(f"{prefix}/docs", include_in_schema=False)
    async def custom_swagger_ui_html():
        """Serve the Swagger UI using the configured documentation assets."""
        return get_swagger_ui_html(
            openapi_url=application.openapi_url,
            title=application.title + " - Swagger UI",
            oauth2_redirect_url=application.swagger_ui_oauth2_redirect_url,
            swagger_js_url="https://unpkg.com/swagger-ui-dist@5.11.7/swagger-ui-bundle.js",
            swagger_css_url="https://unpkg.com/swagger-ui-dist@5.11.7/swagger-ui.css",
        )

    @application.exception_handler(404)
    async def handle_404(request: Request, exc: HTTPException) -> NoReturn:
        """Return the standard API error envelope for missing routes."""
        if is_mini_app_path(request.url.path) and exc.detail == "Not Found":
            exc = HTTPException(404, "Страница недоступна. Открой приложение из бота заново.", headers=exc.headers)
        raise HandlerNotFoundError() from exc

    application.add_middleware(
        CORSMiddleware,
        allow_origins=app_config.api.cors.allow_origins,
        allow_credentials=app_config.api.cors.allow_credentials,
        allow_methods=app_config.api.cors.allow_methods,
        allow_headers=app_config.api.cors.allow_headers,
    )
    application.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)

    application.state.config = app_config
    application.state.api_prefix = prefix

    runtime = create_runtime(app_config, service_name="sw-api")
    application.state.runtime = runtime
    metrics = setup_metrics()

    exception_mapper = ExceptionMapper()
    register_exceptions(exception_mapper)
    connection_manager = runtime.connection_manager
    logger = runtime.logger
    urls_mapper = URLsMapper()
    urls_mapper.add_routes(application.routes)

    connection_manager_dep.init_dispenser(application, connection_manager)
    metrics_dep.init_dispenser(application, metrics)
    logger_dep.init_dispenser(application, logger)

    application.add_middleware(
        ExceptionHandlerMiddleware,
        debug=app_config.api.debug,
        exception_mapper=exception_mapper,
        urls_mapper=urls_mapper,
        errors_metric=metrics.http.errors,
    )
    application.add_middleware(
        ObservabilityMiddleware,
        metrics=metrics,
        urls_mapper=urls_mapper,
    )

    return application


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Own database pools and telemetry for the lifetime of this application."""
    app_config: SWAPIConfig = application.state.config
    async with runtime_lifespan(application.state.runtime, app_config.observability, service_name="sw-api"):
        await logger_dep.from_app(application).ainfo("application is starting")
        yield
