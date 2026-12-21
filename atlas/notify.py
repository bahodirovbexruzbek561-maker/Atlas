"""Telegram notifications (optional). Set TELEGRAM_BOT_TOKEN; TELEGRAM_CHAT_ID is found
automatically from the last message you sent to the bot if you leave it empty."""
from __future__ import annotations

import logging

from .config import Settings

log = logging.getLogger("atlas.notify")


def _chat_id(s: Settings) -> str:
    if s.telegram_chat_id:
        return s.telegram_chat_id
    import httpx

    try:
        r = httpx.get(f"https://api.telegram.org/bot{s.telegram_token}/getUpdates", timeout=10)
        updates = r.json().get("result", [])
    except (httpx.HTTPError, ValueError) as e:
        log.warning("Telegram getUpdates error: %s", e)
        return ""
    for u in reversed(updates):
        chat = (u.get("message") or u.get("my_chat_member") or {}).get("chat")
        if chat:
            s.telegram_chat_id = str(chat["id"])
            return s.telegram_chat_id
    log.warning("Telegram: botga hali xabar yozilmagan, chat id topilmadi")
    return ""


def telegram(s: Settings, text: str) -> None:
    if not s.telegram_token:
        return
    chat = _chat_id(s)
    if not chat:
        return
    import httpx

    try:
        httpx.post(f"https://api.telegram.org/bot{s.telegram_token}/sendMessage",
                   json={"chat_id": chat, "text": text[:4000]}, timeout=10)
    except httpx.HTTPError as e:  # a failed notification must never stop trading logic
        log.warning("Telegram error: %s", e)
