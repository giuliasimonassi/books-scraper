"""Polite async HTTP fetching with timeouts, delay, bounded concurrency and retries."""

from __future__ import annotations

import asyncio
import email.utils
import logging
import random
import time
from dataclasses import dataclass

import httpx

from books_scraper.config import HttpSettings

log = logging.getLogger(__name__)

RETRYABLE_STATUS = {429, 500, 502, 503, 504, 520, 521, 522, 523, 524}
MAX_RETRY_AFTER = 120.0


class FetchError(RuntimeError):
    """A URL could not be fetched after all retries (or failed permanently)."""

    def __init__(self, url: str, message: str, status: int | None = None):
        super().__init__(f"{message} ({url})")
        self.url = url
        self.status = status


@dataclass
class Page:
    url: str  # final URL after redirects
    status: int
    content: bytes
    content_type: str


def parse_retry_after(value: str | None) -> float | None:
    """Return the Retry-After delay in seconds (delta-seconds or HTTP-date)."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return min(float(value), MAX_RETRY_AFTER)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    return max(0.0, min(when.timestamp() - time.time(), MAX_RETRY_AFTER))


class Fetcher:
    """Shares one httpx.AsyncClient; a semaphore caps simultaneous requests."""

    def __init__(self, settings: HttpSettings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self._semaphore = asyncio.Semaphore(max(1, settings.concurrency))
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.timeout),
            headers={"User-Agent": settings.user_agent},
            follow_redirects=True,
            transport=transport,
        )

    async def __aenter__(self) -> Fetcher:
        return self

    async def __aexit__(self, *exc) -> None:
        await self._client.aclose()

    def _backoff(self, attempt: int) -> float:
        delay = min(self.settings.backoff_max, self.settings.backoff_base * (2 ** attempt))
        return delay * (0.5 + random.random() / 2)  # jitter

    async def get(self, url: str) -> Page:
        attempts = self.settings.max_retries + 1
        last_error = "unknown error"
        last_status: int | None = None
        for attempt in range(attempts):
            wait: float | None = None
            async with self._semaphore:
                if self.settings.delay > 0:
                    await asyncio.sleep(self.settings.delay)
                try:
                    response = await self._client.get(url)
                except httpx.TransportError as exc:  # timeouts, connection resets, DNS...
                    last_error = f"{type(exc).__name__}: {exc}"
                    last_status = None
                else:
                    if response.status_code == 200:
                        return Page(
                            url=str(response.url),
                            status=200,
                            content=response.content,
                            content_type=response.headers.get("content-type", ""),
                        )
                    last_status = response.status_code
                    last_error = f"HTTP {response.status_code}"
                    if response.status_code not in RETRYABLE_STATUS:
                        raise FetchError(url, last_error, last_status)
                    wait = parse_retry_after(response.headers.get("retry-after"))
            if attempt == attempts - 1:
                break
            delay = wait if wait is not None else self._backoff(attempt)
            log.warning("Retrying %s after %s (attempt %d/%d, sleeping %.1fs)",
                        url, last_error, attempt + 1, attempts - 1, delay)
            await asyncio.sleep(delay)
        raise FetchError(url, f"giving up after {attempts} attempts: {last_error}", last_status)
