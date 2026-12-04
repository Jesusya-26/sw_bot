"""Expected application failures, independent of HTTP and Telegram."""

from sw_bot.shared.errors import BackendError
from sw_bot.shared.errors.common import EntityNotFoundById


class UnknownActorError(BackendError):
    """The authenticated external or internal identity has no local account."""


class BlockedActorError(BackendError):
    """The local account is blocked from game operations."""


class CharacterNotFoundError(EntityNotFoundById):
    """The requested character identifier has no accessible record in this operation."""

    def __init__(self, character_id: int):
        """Report the unresolved character using the shared entity error contract."""
        super().__init__(character_id, "character")


class CharacterUnavailableError(BackendError):
    """Only an approved, living character can become the active selection."""

    def __init__(self, character_id: int):
        """Capture the character whose status prevents it from becoming the active selection."""
        super().__init__()
        self.character_id = character_id


class ApplicationValidationError(BackendError, ValueError):
    """A validation failure safe to show at an application boundary."""

    def __init__(self, message: str):
        """Keep player-facing validation text separate from the generic backend exception string."""
        super().__init__()
        self.public_message = message


class ConflictError(ApplicationValidationError):
    """The saved state changed or the requested transition is no longer available."""


class RequestNotFoundError(EntityNotFoundById):
    """The requested workflow record could not be found for the caller."""

    def __init__(self, request_id: int):
        """Report the unresolved request using the shared entity error contract."""
        super().__init__(request_id, "request")
