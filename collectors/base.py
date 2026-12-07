"""Common interface so one broken platform never stops the others."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from core.schema import Interaction, Post

Progress = Callable[[str, float], None]  # (message, fraction 0..1)


@dataclass
class CollectParams:
    topic: str
    start: datetime  # UTC, inclusive
    end: datetime  # UTC, exclusive
    extra_terms: list[str] = field(default_factory=list)
    max_posts: int = 0  # 0 = no limit

    @property
    def cap(self) -> float:
        """Posts to collect per platform; no limit when max_posts is 0."""
        return self.max_posts if self.max_posts and self.max_posts > 0 else float("inf")
    include_transcripts: bool = False
    telegram_seeds: list[str] = field(default_factory=list)


@dataclass
class CollectResult:
    platform: str
    posts: list[Post] = field(default_factory=list)
    interactions: list[Interaction] = field(default_factory=list)
    status: str = "ok"  # ok | partial | failed | skipped
    method: str = ""
    warnings: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    leads: list[str] = field(default_factory=list)  # e.g. private invite links for manual review

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)
        if self.status == "ok":
            self.status = "partial"


def noop_progress(msg: str, frac: float) -> None:  # pragma: no cover
    pass
