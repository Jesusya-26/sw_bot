"""Verify the identity attached to a Telegram Mini App launch."""

import hmac
import json
import re
import time
from urllib.parse import parse_qsl


def verified_telegram_id(init_data: str, token: str, *, now: int | None = None) -> int:
    """Require an intact Telegram HMAC and a recent signed user id."""
    if not token or not init_data or len(init_data) > 8192:
        raise ValueError("Invalid Telegram launch")
    try:
        pairs = parse_qsl(init_data, strict_parsing=True, max_num_fields=24, errors="strict")
        fields = dict(pairs)
        supplied = fields.pop("hash")
        if len(fields) + 1 != len(pairs) or not re.fullmatch(r"[0-9a-f]{64}", supplied):
            raise ValueError
        payload = "\n".join(f"{key}={value}" for key, value in sorted(fields.items())).encode()
        key = hmac.digest(b"WebAppData", token.encode(), "sha256")
        if not hmac.compare_digest(hmac.digest(key, payload, "sha256").hex(), supplied):
            raise ValueError
        current = int(time.time()) if now is None else now
        if not -30 <= current - int(fields["auth_date"]) <= 900:
            raise ValueError
        telegram_id = json.loads(fields["user"])["id"]
        if isinstance(telegram_id, bool) or not isinstance(telegram_id, int) or not 0 < telegram_id < 2**63:
            raise ValueError
    except (ValueError, KeyError, TypeError) as error:
        raise ValueError("Invalid Telegram launch") from error
    return telegram_id
