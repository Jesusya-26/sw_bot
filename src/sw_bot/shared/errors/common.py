"""Exceptions connected with entities in db are defined here."""

from sw_bot.shared.errors import BackendError


class EntityNotFoundById(BackendError):
    """Exception to raise when the identifier did not find the requested entity in the database."""

    def __init__(self, requested_id: int, entity: str):
        """Construct from requested identifier and entity (table) name."""
        super().__init__()
        self.requested_id = requested_id
        self.entity = entity


class AccessDeniedError(BackendError):
    """Exception to raise when you do not have access rights to a resource."""

    def __init__(self, requested_id: int, entity: str):
        """Construct from requested identifier and entity (table) name."""
        super().__init__()
        self.requested_id = requested_id
        self.entity = entity
