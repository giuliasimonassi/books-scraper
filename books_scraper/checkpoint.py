"""Local JSON checkpoint so runs can be interrupted and resumed.

A URL counts as *completed* only after the database confirmed the write of its row.
Anything discovered but not completed (including books that were fetched but whose
batch never reached the database) is processed again by `resume`.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

CHECKPOINT_VERSION = 1


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Checkpoint:
    start_url: str
    run_id: str = field(default_factory=lambda: datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    started_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)
    finished_at: str | None = None
    catalogue_count: int | None = None
    listing_next_url: str | None = None  # next listing page still to visit
    listing_complete: bool = False
    listing_pages_visited: list[str] = field(default_factory=list)
    discovered: list[str] = field(default_factory=list)  # ordered, de-duplicated
    completed: list[str] = field(default_factory=list)
    failed: dict[str, dict[str, Any]] = field(default_factory=dict)
    version: int = CHECKPOINT_VERSION

    def __post_init__(self) -> None:
        self._discovered_set = set(self.discovered)
        self._completed_set = set(self.completed)
        if self.listing_next_url is None and not self.listing_complete:
            self.listing_next_url = self.start_url

    # -- discovery -------------------------------------------------------
    def add_discovered(self, urls: list[str]) -> int:
        added = 0
        for url in urls:
            if url not in self._discovered_set:
                self._discovered_set.add(url)
                self.discovered.append(url)
                added += 1
        return added

    def pending(self) -> list[str]:
        """Discovered URLs not yet confirmed in the database and not marked failed."""
        return [u for u in self.discovered if u not in self._completed_set and u not in self.failed]

    # -- outcomes --------------------------------------------------------
    def mark_completed(self, urls: list[str]) -> None:
        for url in urls:
            self.failed.pop(url, None)
            if url not in self._completed_set:
                self._completed_set.add(url)
                self.completed.append(url)

    def mark_failed(self, url: str, stage: str, error: str) -> None:
        previous = self.failed.get(url, {})
        self.failed[url] = {
            "stage": stage,  # listing | fetch | parse | write
            "error": error[:500],
            "attempts": int(previous.get("attempts", 0)) + 1,
            "last_failed_at": utc_now(),
        }

    def is_completed(self, url: str) -> bool:
        return url in self._completed_set

    # -- persistence -----------------------------------------------------
    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("_discovered_set", None)
        data.pop("_completed_set", None)
        return data

    def save(self, path: Path) -> None:
        self.updated_at = utc_now()
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".checkpoint-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(self.to_json(), fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)  # atomic: an interrupted save never corrupts the file

    @classmethod
    def load(cls, path: Path) -> Checkpoint:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("version") != CHECKPOINT_VERSION:
            raise ValueError(f"Unsupported checkpoint version in {path}")
        return cls(**data)
