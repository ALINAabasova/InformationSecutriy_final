"""Telegram Bot API: alerts, and two helper commands for setup.

python -m sysreport.telegram chat-id   shows chat_id of everyone who wrote to the bot
python -m sysreport.telegram test      sends a test message
"""
import logging
import os
import sys

import httpx

log = logging.getLogger("telegram")

# httpx writes full URLs to the log, and the bot token is a part of the URL.
logging.getLogger("httpx").setLevel(logging.WARNING)


class TelegramError(Exception):
    """Safe to print: never contains the token."""


class Telegram:
    def __init__(self, token: str, chat_id: str = "", client: httpx.Client | None = None) -> None:
        self._base = f"https://api.telegram.org/bot{token}"
        self.chat_id = chat_id
        self._client = client or httpx.Client(timeout=10)

    def _call(self, method: str, payload: dict | None = None):
        try:
            answer = self._client.post(f"{self._base}/{method}", json=payload or {})
            data = answer.json()
        except httpx.HTTPError as error:
            # "from None": the original error may hold the URL with the token.
            raise TelegramError(f"{method}: {type(error).__name__}") from None
        except ValueError:
            raise TelegramError(f"{method}: HTTP {answer.status_code}, not JSON") from None
        if not data.get("ok"):
            raise TelegramError(f"{method}: {data.get('description', 'unknown error')}")
        return data["result"]

    def send(self, text: str) -> None:
        self._call("sendMessage", {"chat_id": self.chat_id, "text": text})

    def chats(self) -> dict[int, str]:
        found = {}
        for update in self._call("getUpdates"):
            chat = (update.get("message") or {}).get("chat")
            if chat:
                found[chat["id"]] = chat.get("title") or chat.get("first_name") or "?"
        return found


def from_env() -> Telegram | None:
    token, chat_id = os.getenv("TELEGRAM_BOT_TOKEN", ""), os.getenv("TELEGRAM_CHAT_ID", "")
    return Telegram(token, chat_id) if token and chat_id else None


def main() -> None:
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    if command not in ("chat-id", "test"):
        raise SystemExit(__doc__)
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is empty in .env")
    try:
        if command == "chat-id":
            chats = Telegram(token).chats()
            for chat_id, name in chats.items():
                print(f"{chat_id}  {name}")
            if not chats:
                print("No messages yet. Send /start to your bot and run this again.")
        else:
            bot = from_env()
            if bot is None:
                raise SystemExit("TELEGRAM_CHAT_ID is empty in .env")
            bot.send("✅ System Report: бот подключён")
            print("Sent")
    except TelegramError as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
