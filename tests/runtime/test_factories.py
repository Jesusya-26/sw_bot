"""Application factories can be composed repeatedly without global state damage."""

import unittest
from unittest.mock import AsyncMock, Mock, patch

from sw_bot.bootstrap.runtime import Runtime
from sw_bot.config import BotConfig, SWAPIConfig, SWBotConfig
from sw_bot.interfaces.http import factory as http_factory
from sw_bot.interfaces.http.routers import list_of_routers
from sw_bot.interfaces.telegram.context import BotContext
from sw_bot.interfaces.telegram.factory import create_dispatcher
from tests.business.documents import MemoryDocumentStore


class FactoryTests(unittest.TestCase):
    def test_http_factory_does_not_start_process_resources(self):
        with (
            patch("sw_bot.bootstrap.runtime.configure_logging") as configure_logging,
            patch("sw_bot.bootstrap.runtime.OpenTelemetryAgent") as telemetry,
            patch("sw_bot.database.manager.create_async_engine") as create_engine,
        ):
            application = http_factory.create_app(SWAPIConfig.get_example())
        configure_logging.assert_not_called()
        telemetry.assert_not_called()
        create_engine.assert_not_called()
        self.assertFalse(application.state.runtime.connection_manager.initialized)

    def test_http_debug_filter_is_repeatable_and_preserves_router_definitions(self):
        original_routes = [tuple(router.routes) for router in list_of_routers]
        runtime = Runtime(connection_manager=Mock(), logger=Mock(), documents=MemoryDocumentStore())
        applications = []
        with patch.object(http_factory, "create_runtime", return_value=runtime):
            for debug in (False, True, False):
                config = SWAPIConfig.get_example()
                config.api.debug = debug
                applications.append(http_factory.create_app(config, prefix="/platform"))

        paths = [{route.path for route in application.routes} for application in applications]
        self.assertFalse(any(path.startswith("/platform/debug") for path in paths[0]))
        self.assertFalse(any(path.startswith("/platform/debug") for path in paths[1]))
        self.assertEqual(paths[0], paths[2])
        self.assertIn("/platform/openapi", paths[0])
        self.assertIn("/platform/docs", paths[0])
        self.assertEqual(original_routes, [tuple(router.routes) for router in list_of_routers])
        for application in applications:
            self.assertIs(runtime, application.state.runtime)

    def test_explicit_http_config_does_not_read_environment_config(self):
        runtime = Runtime(connection_manager=Mock(), logger=Mock(), documents=MemoryDocumentStore())
        with (
            patch.object(http_factory, "create_runtime", return_value=runtime),
            patch.object(SWAPIConfig, "from_file", side_effect=AssertionError("Unexpected file read")),
        ):
            application = http_factory.create_app(SWAPIConfig.get_example())
        self.assertIs(runtime, application.state.runtime)

    def test_telegram_dispatchers_own_distinct_routers(self):
        manager = Mock()
        runtime = Runtime(connection_manager=manager, logger=Mock(), documents=MemoryDocumentStore())
        api_config = SWAPIConfig.get_example()
        config = SWBotConfig(
            bot=BotConfig(token="test-token"), db=api_config.db, observability=api_config.observability
        )
        context = BotContext(config=config, runtime=runtime, metrics=Mock())
        first = create_dispatcher(context)
        second = create_dispatcher(context)

        self.assertTrue(first.sub_routers)
        self.assertEqual(len(first.sub_routers), len(second.sub_routers))
        for first_router, second_router in zip(first.sub_routers, second.sub_routers):
            self.assertIsNot(first_router, second_router)
            self.assertIs(first, first_router.parent_router)
            self.assertIs(second, second_router.parent_router)
        manager.refresh.assert_not_called()


class HTTPLifespanTests(unittest.IsolatedAsyncioTestCase):
    async def test_application_shutdown_closes_owned_runtime(self):
        manager = Mock(shutdown=AsyncMock())
        runtime = Runtime(connection_manager=manager, logger=Mock(ainfo=AsyncMock()), documents=MemoryDocumentStore())
        with patch.object(http_factory, "create_runtime", return_value=runtime):
            application = http_factory.create_app(SWAPIConfig.get_example())

        with (
            patch("sw_bot.bootstrap.runtime.OpenTelemetryAgent") as telemetry,
            patch("sw_bot.bootstrap.runtime.configure_logging"),
        ):
            async with application.router.lifespan_context(application):
                manager.shutdown.assert_not_awaited()
            manager.shutdown.assert_awaited_once()
            telemetry.return_value.shutdown.assert_called_once()


if __name__ == "__main__":
    unittest.main()
