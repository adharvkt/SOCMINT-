"""One common record for every post on every platform."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class Media:
    type: str  # photo | video | thumbnail
    url: str
    local_path: str = ""
    phash: str = ""


@dataclass
class Post:
    platform: str  # x | youtube | telegram
    post_id: str
    url: str
    timestamp: datetime  # always UTC
    text: str
    author_id: str
    author_handle: str
    author_name: str = ""
    author_created_at: datetime | None = None
    author_followers: int | None = None
    author_avatar_url: str = ""
    author_avatar_phash: str = ""
    kind: str = "post"  # post | comment | video | retweet | quote | reply
    lang: str = ""
    likes: int | None = None
    shares: int | None = None  # retweets / forwards
    replies: int | None = None
    views: int | None = None
    engagement_approx: bool = False  # True when numbers were rounded (e.g. "1.2K")
    media: list[Media] = field(default_factory=list)
    hashtags: list[str] = field(default_factory=list)
    mentions: list[str] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    reply_to: str = ""
    quote_of: str = ""
    retweet_of: str = ""
    forwarded_from: str = ""  # Telegram: source channel / post url
    source_query: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
    # filled by analysis
    narrative_id: int = -1

    @property
    def account_key(self) -> str:
        return f"{self.platform}:{self.author_id}"

    @property
    def engagement(self) -> int:
        return sum(v or 0 for v in (self.likes, self.shares, self.replies))

    def to_dict(self) -> dict:
        d = asdict(self)
        d["timestamp"] = iso(self.timestamp)
        d["author_created_at"] = iso(self.author_created_at)
        d["account_key"] = self.account_key
        d["engagement"] = self.engagement
        return d

    def to_row(self) -> dict:
        """Flat row for CSV."""
        d = self.to_dict()
        d["photos"] = " | ".join(m["url"] for m in d["media"] if m["type"] in ("photo", "thumbnail"))
        d["videos"] = " | ".join(m["url"] for m in d["media"] if m["type"] == "video")
        d["hashtags"] = " ".join(d["hashtags"])
        d["mentions"] = " ".join(d["mentions"])
        d["urls"] = " | ".join(d["urls"])
        d.pop("media", None)
        d.pop("extra", None)
        return d

    @staticmethod
    def from_dict(d: dict) -> "Post":
        d = dict(d)
        d.pop("account_key", None)
        d.pop("engagement", None)
        d["timestamp"] = parse_dt(d["timestamp"])
        d["author_created_at"] = parse_dt(d.get("author_created_at"))
        d["media"] = [Media(**m) for m in d.get("media", [])]
        return Post(**d)


@dataclass
class Interaction:
    """An amplification link between two accounts (retweet, quote, reply, mention, forward)."""
    platform: str
    src: str  # account_key that amplifies
    dst: str  # account_key that is amplified
    type: str
    post_id: str = ""
    timestamp: datetime | None = None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["timestamp"] = iso(self.timestamp)
        return d


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def parse_dt(v: Any) -> datetime | None:
    if v in (None, "", "None"):
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v, tz=timezone.utc)
    s = str(v).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        from email.utils import parsedate_to_datetime

        try:
            dt = parsedate_to_datetime(s)
        except Exception:
            try:  # X legacy format: "Wed Oct 10 20:19:24 +0000 2018"
                dt = datetime.strptime(s, "%a %b %d %H:%M:%S %z %Y")
            except Exception:
                return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
