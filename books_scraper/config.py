"""Runtime settings and credential loading."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_START_URL = "https://books.toscrape.com/"
DEFAULT_STATE_DIR = Path("state")
TABLE_NAME = "books"


class ConfigError(RuntimeError):
    """Raised when required configuration is missing."""


@dataclass(frozen=True)
class HttpSettings:
    timeout: float = 20.0
    delay: float = 0.3
    concurrency: int = 3
    max_retries: int = 5
    backoff_base: float = 1.0
    backoff_max: float = 30.0
    user_agent: str = "books-scraper/1.0 (+https://books.toscrape.com/ sandbox)"


@dataclass(frozen=True)
class SupabaseSettings:
    url: str
    service_role_key: str


def load_supabase_settings(env_file: str | None = ".env") -> SupabaseSettings:
    """Read Supabase credentials from the environment (optionally a local .env).

    Values already present in the environment take precedence over the file.
    The key itself is never logged or printed.
    """
    if env_file and Path(env_file).is_file():
        load_dotenv(env_file, override=False)

    url = os.environ.get("SUPABASE_URL", "").strip()
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    missing = [
        name
        for name, value in (("SUPABASE_URL", url), ("SUPABASE_SERVICE_ROLE_KEY", key))
        if not value or value.startswith("your-")
    ]
    if missing:
        raise ConfigError(
            "Missing Supabase configuration: "
            + ", ".join(missing)
            + ". Copy .env.example to .env and fill in your project values."
        )
    return SupabaseSettings(url=url.rstrip("/"), service_role_key=key)
