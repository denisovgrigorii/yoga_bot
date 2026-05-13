from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass
class Config:
    bot_token: str
    admin_ids: set[int]
    database_url: str

    @classmethod
    def from_env(cls) -> Config:
        token = os.environ.get("BOT_TOKEN", "")
        if not token:
            raise ValueError("BOT_TOKEN environment variable is not set")

        raw_ids = os.environ.get("ADMIN_IDS", "")
        admin_ids: set[int] = set()
        if raw_ids:
            for part in raw_ids.split(","):
                part = part.strip()
                if part:
                    admin_ids.add(int(part))

        db_url = os.environ.get(
            "DATABASE_URL", "sqlite+aiosqlite:///./yoga_bot.db"
        )
        return cls(bot_token=token, admin_ids=admin_ids, database_url=db_url)


config = Config.from_env()
