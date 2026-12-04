"""Normalize bounded public registration references without fetching their contents."""

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.messages import text as copy_text
from sw_bot.modules.workflow.contracts import normalize_post_url

MAX_ORIGIN_POSTS = 10
MAX_NEW_ORIGIN_POSTS = 1


def normalize_questionnaire_url(value: str | None, *, required: bool = False) -> str | None:
    """Accept a plain HTTP URL; an absent legacy reference remains absent."""
    if value is None or isinstance(value, str) and not value.strip():
        if required:
            raise ApplicationValidationError(copy_text("characters.profile_links.normalize_questionnaire_url.text_01"))
        return None
    if not isinstance(value, str) or any(
        character.isspace() or ord(character) < 33 or ord(character) == 127 for character in value
    ):
        raise ApplicationValidationError(copy_text("characters.profile_links.normalize_questionnaire_url.text_02"))
    return normalize_post_url(value)


def first_origin_post(value) -> str | None:
    """Display one link without discarding any of the stored historical references."""
    return value[0] if isinstance(value, (list, tuple)) and value else None


def normalize_origin_post_urls(value, *, required: bool = False, single: bool = False) -> list[str]:
    """Accept one link on new input and retain compatibility with stored lists."""
    if value is None:
        value = []
    if isinstance(value, (list, tuple)) and single and len(value) > MAX_NEW_ORIGIN_POSTS:
        raise ApplicationValidationError(copy_text("characters.profile_links.one_origin_post"))
    if not isinstance(value, (list, tuple)) or len(value) > MAX_ORIGIN_POSTS:
        raise ApplicationValidationError(
            copy_text("characters.profile_links.normalize_origin_post_urls.text_01", MAX_ORIGIN_POSTS=MAX_ORIGIN_POSTS)
        )
    result = []
    for entry in value:
        if not isinstance(entry, str) or not entry.strip():
            raise ApplicationValidationError(copy_text("characters.profile_links.normalize_origin_post_urls.text_02"))
        normalized = normalize_questionnaire_url(entry, required=True)
        if normalized not in result:
            result.append(normalized)
    if required and not result:
        raise ApplicationValidationError(copy_text("characters.profile_links.normalize_origin_post_urls.text_03"))
    return result
