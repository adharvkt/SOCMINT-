"""Times shown to the user. DISPLAY_TIMEZONE in config.env (e.g. Europe/London, America/New_York, Asia/Kolkata);
empty = the time zone of the computer running the tool. All data is stored in UTC."""
from __future__ import annotations

import os
from datetime import datetime, timezone, tzinfo


def tz() -> tzinfo:
    name = os.getenv("DISPLAY_TIMEZONE", "").strip()
    if name:
        try:
            from zoneinfo import ZoneInfo

            return ZoneInfo(name)
        except Exception:
            pass
    return datetime.now().astimezone().tzinfo or timezone.utc


def tz_name() -> str:
    """IANA name for the HTML report ('' = the reader's browser time zone)."""
    return os.getenv("DISPLAY_TIMEZONE", "").strip()


def label() -> str:
    return datetime.now(tz()).strftime("%Z") or "local"


def fmt(s, with_date: bool = True, with_year: bool = True) -> str:
    if not s:
        return ""
    try:
        d = s if isinstance(s, datetime) else datetime.fromisoformat(str(s))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        d = d.astimezone(tz())
    except ValueError:
        return str(s)
    f = ("%d %b %Y, %H:%M" if with_year else "%d %b %H:%M") if with_date else "%H:%M"
    return d.strftime(f) + " " + label()
