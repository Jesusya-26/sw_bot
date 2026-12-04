"""Business services are shared by transports without trusting role claims."""

import unittest
from unittest.mock import AsyncMock, Mock, patch

from sw_bot.application import errors
from sw_bot.bootstrap.runtime import Runtime
from sw_bot.config import SWAPIConfig
from sw_bot.interfaces.http.exceptions.mapper import ExceptionMapper
from sw_bot.interfaces.http.exceptions.registration import register_exceptions
from sw_bot.interfaces.telegram.context import BotContext
from sw_bot.interfaces.telegram.middlewares.dependencies import DependencyMiddleware
from sw_bot.shared.errors.common import EntityNotFoundById
from tests.business.documents import MemoryDocumentStore


class ApplicationIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def make_runtime(self):
        return Runtime(connection_manager=Mock(), logger=Mock(), documents=MemoryDocumentStore())

    def test_runtime_exposes_stable_business_services(self):
        runtime = self.make_runtime()
        self.assertTrue(hasattr(runtime, "services"), "Runtime has no business service composition")
        self.assertIs(runtime.services, runtime.services)
        self.assertTrue(callable(runtime.services.characters.get_active))
        self.assertTrue(callable(runtime.services.characters.select_active))
        for name in (
            "dossiers",
            "workflow",
            "catalogs",
            "character_queries",
            "villages",
            "administration",
            "notifications",
            "conversations",
        ):
            self.assertTrue(hasattr(runtime.services, name), name)

    async def test_telegram_injects_shared_business_services(self):
        runtime = self.make_runtime()
        context = BotContext(config=Mock(), runtime=runtime, metrics=Mock())
        data = {}

        async def handler(_event, _data):
            return "handled"

        result = await DependencyMiddleware(context)(handler, Mock(), data)
        self.assertEqual("handled", result)
        self.assertIn("services", data)
        self.assertIs(runtime.services, data["services"])

    def test_http_maps_domain_error_subclasses_without_leaking_internals(self):
        class MissingCharacter(EntityNotFoundById):
            pass

        mapper = ExceptionMapper()
        register_exceptions(mapper)
        response = mapper.apply(MissingCharacter(17, "character"))
        self.assertEqual(404, response.status_code)
        self.assertTrue(mapper.is_known(MissingCharacter(17, "character")))
        self.assertEqual(404, mapper.get_status_code(MissingCharacter(17, "character")))

    def test_http_maps_expected_application_failures(self):
        mapper = ExceptionMapper()
        register_exceptions(mapper)
        for error, status in (
            (errors.UnknownActorError(), 403),
            (errors.BlockedActorError(), 403),
            (errors.CharacterNotFoundError(17), 404),
            (errors.CharacterUnavailableError(17), 409),
        ):
            with self.subTest(error=type(error).__name__):
                response = mapper.apply(error)
                self.assertEqual(status, response.status_code)
                self.assertNotIn(b"traceback", response.body.lower())

    def test_http_exposes_the_same_services_as_runtime(self):
        """Check the application factory exposes the same services as the runtime."""
        from sw_bot.interfaces.http.factory import create_app

        runtime = self.make_runtime()
        with patch("sw_bot.interfaces.http.factory.create_runtime", return_value=runtime):
            application = create_app(SWAPIConfig.get_example())
        self.assertIs(runtime.services, application.state.runtime.services)


if __name__ == "__main__":
    unittest.main()
