"""Base application exception class is defined here."""


class BackendError(Exception):
    """
    Base application exception to inherit from.
    """

    def __str__(self) -> str:
        """Return the generic backend error text used at external boundaries."""
        return "Unexpected error happened in Shinobi Way backend"
