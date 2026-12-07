"""Loads settings from config.env. Secrets are never printed or written to reports."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
RUNS_DIR = DATA_DIR / "runs"
MEDIA_DIR = DATA_DIR / "media"
for _d in (DATA_DIR, RUNS_DIR, MEDIA_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def _load_env_file(path: Path) -> None:
    """Small .env reader (python-dotenv is used when installed)."""
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(path, override=True)
        return
    except Exception:
        pass
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ[k.strip()] = v.strip().strip('"').strip("'")


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


UNLIMITED = 10 ** 9  # "no limit": 0 or an empty value in config.env


@dataclass
class Settings:
    youtube_api_key: str = ""
    x_cookies: list[str] = field(default_factory=list)
    x_user_agent: str = ""
    x_username: str = ""
    x_password: str = ""
    x_email: str = ""
    x_email_password: str = ""
    proxy: str = ""
    fact_check_api_key: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-flash-latest"
    max_claim_checks: int = UNLIMITED
    max_media_checks: int = UNLIMITED
    max_posts_per_platform: int = 0
    youtube_daily_unit_budget: int = 8000
    copost_window_minutes: float = 5
    creation_window_days: int = 7
    min_group_signals: int = 2
    min_group_size: int = 2
    telegram_max_channels: int = UNLIMITED
    telegram_snowball_hops: int = 2
    request_min_delay: float = 2.0
    retention_days: int = 90
    embedding_model: str = "paraphrase-multilingual-MiniLM-L12-v2"
    nli_model: str = "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7"
    clip_model: str = "clip-ViT-B-32"
    use_ml_models: bool = True
    trust_verified: str = "official"  # official = X grey/gold + verified Telegram; all = also paid blue ticks; none

    # ---- status helpers (never expose the values themselves) ----
    @property
    def has_youtube(self) -> bool:
        return bool(self.youtube_api_key)

    @property
    def has_x(self) -> bool:
        return bool(self.x_cookies) or bool(self.x_username and self.x_password)

    def status(self) -> dict:
        return {
            "YouTube API key": self.has_youtube,
            "X cookies": bool(self.x_cookies),
            "X User-Agent": bool(self.x_user_agent),
            "X backup login": bool(self.x_username and self.x_password),
            "Extra X accounts": max(0, len(self.x_cookies) - 1),
            "Telegram": True,
            "Proxy": bool(self.proxy),
            "Gemini AI key": bool(self.gemini_api_key),
            "Fact Check API key": bool(self.fact_check_api_key),
        }


def load_settings(env_path: Path | None = None) -> Settings:
    _load_env_file(env_path or (ROOT / "config.env"))
    g = os.environ.get
    cookies = [c for c in (g("X_COOKIES", ""), g("X_COOKIES_2", ""), g("X_COOKIES_3", "")) if c.strip()]
    def _limit(name: str) -> int:
        """0, empty or missing = no limit."""
        v = _int(name, 0)
        return v if v > 0 else UNLIMITED

    return Settings(
        youtube_api_key=g("YOUTUBE_API_KEY", "").strip(),
        x_cookies=[c.strip() for c in cookies],
        x_user_agent=g("X_USER_AGENT", "").strip(),
        x_username=g("X_USERNAME", "").strip(),
        x_password=g("X_PASSWORD", "").strip(),
        x_email=g("X_EMAIL", "").strip(),
        x_email_password=g("X_EMAIL_PASSWORD", "").strip(),
        proxy=g("PROXY", "").strip(),
        fact_check_api_key=g("FACT_CHECK_API_KEY", "").strip(),
        gemini_api_key=",".join(k.strip() for k in (g("GEMINI_API_KEY", ""), g("GEMINI_API_KEY_2", ""), g("GEMINI_API_KEY_3", ""))
                                if k.strip()),
        gemini_model=g("GEMINI_MODEL", "").strip() or "gemini-flash-latest",
        max_claim_checks=_limit("MAX_CLAIM_CHECKS"),
        max_media_checks=_limit("MAX_MEDIA_CHECKS"),
        max_posts_per_platform=_int("MAX_POSTS_PER_PLATFORM", 0),
        youtube_daily_unit_budget=_int("YOUTUBE_DAILY_UNIT_BUDGET", 8000),
        copost_window_minutes=_float("COPOST_WINDOW_MINUTES", 5.0),
        creation_window_days=_int("CREATION_WINDOW_DAYS", 7),
        min_group_signals=_int("MIN_GROUP_SIGNALS", 2),
        min_group_size=_int("MIN_GROUP_SIZE", 2),
        telegram_max_channels=_limit("TELEGRAM_MAX_CHANNELS"),
        telegram_snowball_hops=_int("TELEGRAM_SNOWBALL_HOPS", 2),
        request_min_delay=_float("REQUEST_MIN_DELAY_SECONDS", 2.0),
        retention_days=_int("RETENTION_DAYS", 90),
        embedding_model=g("EMBEDDING_MODEL", "") or "paraphrase-multilingual-MiniLM-L12-v2",
        nli_model=g("NLI_MODEL", "") or "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7",
        clip_model=g("CLIP_MODEL", "") or "clip-ViT-B-32",
        trust_verified=(g("TRUST_VERIFIED", "official").strip().lower() or "official"),
        use_ml_models=(g("USE_ML_MODELS", "1").strip().lower() not in ("0", "false", "no")),
    )