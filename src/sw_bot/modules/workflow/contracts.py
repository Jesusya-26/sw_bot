"""Immutable application views and submission input normalization."""

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.messages import text as copy_text

POST_PURPOSES = {
    "stats": "Изменение статов",
    "combat": "Боевая техника",
    "social": "Социальная техника",
    "equipment": "Снаряжение и покупки",
    "mission": "Миссия",
    "battle": "Бой",
    "other": "Другое",
}
MAX_POST_BATCH = 20


def post_links(snapshot):
    """Use all submitted links, including requests created before batches existed."""
    url = snapshot.get("url")
    return snapshot.get("post_urls") or ([url] if url else [])


@dataclass(frozen=True)
class DraftDTO:
    """Persisted workflow draft with its owner, revision and editable payload."""

    draft_id: int
    kind: str
    step: str
    version: int
    payload: dict[str, Any]
    is_closed: bool = False

    @property
    def revision(self) -> int:
        """Expose the persisted draft version under the revision terminology."""
        return self.version


@dataclass(frozen=True)
# pylint: disable-next=too-many-instance-attributes
class RequestDTO:
    """Authorized request data with its original submission time and current account name."""

    request_id: int
    request_type: str
    status: str
    submitter_user_id: int
    subject_character_id: int | None
    subject_village_id: int | None
    description: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    reviewed_payload: dict[str, Any] | None = None
    effects: tuple[dict[str, Any], ...] = ()
    review_note: str | None = None
    result_character_id: int | None = None
    created_at: datetime | None = None
    submitter_username: str | None = None
    submitter_display_name: str | None = None
    registration_request_id: int | None = None

    @property
    def target_character_id(self) -> int | None:
        """Return the subject of the request when a character is associated."""
        return self.subject_character_id

    @property
    def village_id(self) -> int | None:
        """Return the village associated with the request subject."""
        return self.subject_village_id


@dataclass(frozen=True)
# pylint: disable-next=too-many-instance-attributes
class DecisionPreview:
    """Current review snapshot, validation issues and projected decision effects."""

    request: RequestDTO
    version: int
    snapshot: dict[str, Any]
    effects: tuple[dict[str, Any], ...]
    resolutions: dict[str, Any]
    before: dict[str, Any]
    after: dict[str, Any]
    issues: tuple[str, ...] = ()
    effect_changes: tuple[dict[str, Any], ...] = ()

    @property
    def can_approve(self) -> bool:
        """Report whether the current request and findings permit approval."""
        return not self.issues and self.request.status == "pending"


def normalize_post_url(url: str) -> str:
    """Validate a post link and canonicalize its stable identity for deduplication."""
    if not isinstance(url, str) or len(url) > 1024:
        raise ApplicationValidationError(copy_text("workflow.contracts.normalize_post_url.text_01"))
    try:
        url = url.strip()
        if any(character.isspace() or ord(character) < 32 or character in "<>" for character in url):
            raise ValueError("invalid URL characters")
        parsed = urlsplit(url)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("invalid URL")
        if re.search(r"https?://", parsed.path, re.I):
            raise ValueError("joined URLs")
        if any(ord(character) < 33 for character in parsed.netloc):
            raise ValueError("invalid host")
        port = parsed.port
        host = parsed.hostname.lower()
        if host in {"t.me", "telegram.me", "www.t.me", "www.telegram.me"} and port in {None, 80, 443}:
            path = parsed.path.strip("/")
            private = re.fullmatch(r"c/(\d+)/(?:\d+/)?(\d+)", path)
            public = re.fullmatch(r"(?:s/)?([a-zA-Z][a-zA-Z0-9_]{2,})/(?:\d+/)?(\d+)", path)
            if private:
                return f"https://t.me/c/{int(private[1])}/{int(private[2])}"
            if public:
                return f"https://t.me/{public[1].lower()}/{int(public[2])}"
            raise ValueError("not a Telegram post link")
        if ":" in host:
            host = f"[{host}]"
        if port is not None and not (
            parsed.scheme.lower() == "https" and port == 443 or parsed.scheme.lower() == "http" and port == 80
        ):
            host += f":{port}"
        return urlunsplit((parsed.scheme.lower(), host, parsed.path or "/", parsed.query, ""))
    except (ValueError, AttributeError) as exc:
        raise ApplicationValidationError(copy_text("workflow.contracts.normalize_post_url.text_02")) from exc


def stored_post_identity(url):
    """Canonicalize legacy links while retaining historical invalid rows."""
    try:
        return normalize_post_url(url)
    except ApplicationValidationError:
        return url


def normalize_post_batch(urls, post_type):
    """Validate the batch before any submission or moderation state is written."""
    if not 1 <= len(urls) <= MAX_POST_BATCH:
        raise ApplicationValidationError(f"Добавь от 1 до {MAX_POST_BATCH} ссылок.")
    if post_type not in {"solo", "co_role"}:
        raise ApplicationValidationError("Проверь вид постов.")
    normalized = []
    for line, url in enumerate(urls, 1):
        try:
            normalized.append(normalize_post_url(url))
        except ApplicationValidationError as exc:
            raise ApplicationValidationError(
                f"Проверь ссылку {line}. Нужна полная ссылка, начинающаяся с https:// или http://."
            ) from exc
    if len(set(normalized)) != len(normalized):
        raise ApplicationValidationError("В списке есть одинаковые ссылки. Оставь каждую ссылку один раз.")
    return normalized


def parse_post_links(text: str, post_type: str) -> list[str]:
    """Split pasted links at whitespace or Telegram-style angle delimiters."""
    return normalize_post_batch([part for part in re.split(r"[\s<>]+", text) if part], post_type)
