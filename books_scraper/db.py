"""Supabase persistence (all writes happen here, on the Python side)."""

from __future__ import annotations

import logging
from typing import Any, Protocol

from postgrest import CountMethod, ReturnMethod

from books_scraper.config import TABLE_NAME, SupabaseSettings

log = logging.getLogger(__name__)


class BookWriter(Protocol):
    def upsert(self, rows: list[dict[str, Any]]) -> int:
        """Upsert rows by UPC and return the number of rows the database confirmed."""


class SupabaseBookStore:
    def __init__(self, settings: SupabaseSettings):
        from supabase import create_client  # imported lazily so dry runs need no credentials

        self._client = create_client(settings.url, settings.service_role_key)
        self._table = TABLE_NAME

    def upsert(self, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        # ON CONFLICT (upc) DO UPDATE only touches the columns we send, so the generated
        # id and created_at of existing rows are preserved.
        response = (
            self._client.table(self._table)
            .upsert(rows, on_conflict="upc", returning=ReturnMethod.representation)
            .execute()
        )
        confirmed = len(response.data or [])
        if confirmed != len(rows):
            raise RuntimeError(f"Supabase confirmed {confirmed} of {len(rows)} rows")
        return confirmed

    # -- verification helpers -----------------------------------------
    def count_for_source(self, url_prefix: str) -> int:
        response = (
            self._client.table(self._table)
            .select("id", count=CountMethod.exact, head=True)
            .like("source_url", f"{url_prefix}%")
            .execute()
        )
        return int(response.count or 0)

    def fetch_for_source(self, url_prefix: str, columns: str = "*") -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        page_size = 1000
        start = 0
        while True:
            response = (
                self._client.table(self._table)
                .select(columns)
                .like("source_url", f"{url_prefix}%")
                .order("id")
                .range(start, start + page_size - 1)
                .execute()
            )
            batch = response.data or []
            rows.extend(batch)
            if len(batch) < page_size:
                return rows
            start += page_size
