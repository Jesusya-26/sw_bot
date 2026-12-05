"""Project a dossier for presentation without changing persisted content."""


async def presentation_for_current(services, telegram_id: int, character_id: int) -> bool:
    """Apply personal masking only to the viewer's active character."""
    current = await services.character_queries.get_current(telegram_id=telegram_id)
    return bool(
        current is not None
        and current.character_id == character_id
        and await services.identity.get_presentation_mode(telegram_id=telegram_id)
    )
