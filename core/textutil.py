"""Text helpers: cleaning, script/language detection, Manglish detection, link parsing."""
from __future__ import annotations

import re
import unicodedata
from urllib.parse import parse_qs, urlparse, urlunparse

URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.I)
MENTION_RE = re.compile(r"(?<!\w)@([A-Za-z0-9_]{2,32})")
HASHTAG_RE = re.compile(r"(?<!\w)#([\wഀ-ൿऀ-ॿ]{2,80})", re.UNICODE)
TG_LINK_RE = re.compile(r"(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)/(?:s/)?([A-Za-z][A-Za-z0-9_]{3,31})(?:/(\d+))?", re.I)
TG_RESERVED = {"joinchat", "addstickers", "share", "proxy", "socks", "iv", "login", "addlist", "boost", "setlanguage", "addemoji", "contact", "c"}
YT_ID_RE = re.compile(r"(?:youtube\.com/(?:watch\?v=|shorts/|live/|embed/)|youtu\.be/)([A-Za-z0-9_-]{11})")
X_STATUS_RE = re.compile(r"(?:twitter\.com|x\.com)/([A-Za-z0-9_]{1,15})/status/(\d+)")

# Very common romanised Malayalam words. 3+ hits in a Latin-script text => "Manglish".
MANGLISH_WORDS = {
    "aanu", "anu", "alle", "ente", "njan", "njangal", "ningal", "ningalude", "illa", "undo", "und", "undu",
    "venda", "vendi", "poyi", "pokunnu", "cheyyan", "cheyyunnu", "enthu", "enth", "entha", "oru", "ithu",
    "athu", "ivide", "avide", "kollam", "pinne", "chetta", "chechi", "mone", "mol", "ennu", "ennal",
    "pakshe", "ningalkku", "enikku", "enik", "avan", "aval", "avar", "nammal", "nammude", "ippo", "ippol",
    "sheri", "shari", "kure", "onnum", "okke", "ille", "aano", "alla", "vannu", "varum", "paranju", "parayu",
    "kitti", "kittum", "panam", "paisa", "bankil", "kalanju", "sathyam", "nunna", "vartha",
}

STOPWORDS = {
    # English
    "the", "a", "an", "and", "or", "but", "if", "of", "to", "in", "on", "for", "with", "at", "by", "from",
    "is", "are", "was", "were", "be", "been", "it", "its", "this", "that", "these", "those", "as", "not", "no",
    "you", "your", "we", "our", "they", "their", "he", "she", "his", "her", "i", "me", "my", "so", "do", "does",
    "did", "have", "has", "had", "will", "would", "can", "could", "just", "about", "all", "more", "now", "up",
    "out", "what", "who", "how", "why", "when", "rt", "via", "amp", "https", "http", "co", "www", "com",
    "get", "got", "than", "then", "there", "here", "one", "also", "very", "into", "over", "after", "before",
    # Manglish fillers
    "aanu", "anu", "alle", "oru", "ithu", "athu", "pinne", "okke", "ennu", "und", "undu", "illa",
    # Malayalam fillers
    "ഒരു", "ആണ്", "ഈ", "ആ", "എന്ന്", "ഇത്", "അത്", "ഉണ്ട്", "ഇല്ല", "എന്നാൽ", "പക്ഷേ", "ഞാൻ", "നമ്മുടെ",
}


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s or "")


def clean_for_nlp(text: str) -> str:
    t = nfc(text)
    t = URL_RE.sub(" ", t)
    t = MENTION_RE.sub(" ", t)
    t = t.replace("#", " ")
    t = re.sub(r"[​-‍﻿]", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def normalize_for_dupes(text: str) -> str:
    """Aggressive normalisation for near-duplicate detection."""
    t = clean_for_nlp(text).lower()
    t = re.sub(r"[^\w\s]", " ", t, flags=re.UNICODE)
    t = re.sub(r"\d+", "0", t)
    return re.sub(r"\s+", " ", t).strip()


def detect_script_lang(text: str) -> str:
    """Cheap, dependency-free language guess: ml, hi, ml-Latn (Manglish), en, other."""
    t = text or ""
    ml = sum(1 for ch in t if "ഀ" <= ch <= "ൿ")
    hi = sum(1 for ch in t if "ऀ" <= ch <= "ॿ")
    latin = sum(1 for ch in t if ch.isascii() and ch.isalpha())
    total = ml + hi + latin
    if total == 0:
        return "other"
    if ml / total > 0.3:
        return "ml"
    if hi / total > 0.3:
        return "hi"
    words = set(re.findall(r"[a-z]+", t.lower()))
    if len(words & MANGLISH_WORDS) >= 2:
        return "ml-Latn"
    try:
        from langdetect import detect  # type: ignore

        return detect(t)
    except Exception:
        return "en"


def maybe_transliterate_manglish(text: str) -> str:
    """Manglish -> Malayalam script using AI4Bharat IndicXlit when installed; otherwise unchanged."""
    try:
        from ai4bharat.transliteration import XlitEngine  # type: ignore
    except Exception:
        return text
    global _XLIT
    try:
        _XLIT  # noqa
    except NameError:
        _XLIT = XlitEngine("ml", beam_width=4, rescore=False)
    try:
        return _XLIT.translit_sentence(text)["ml"]
    except Exception:
        return text


def extract_urls(text: str) -> list[str]:
    return [u.rstrip(".,!?;:") for u in URL_RE.findall(text or "")]


def extract_hashtags(text: str) -> list[str]:
    return list(dict.fromkeys(h.lower() for h in HASHTAG_RE.findall(text or "")))


def extract_mentions(text: str) -> list[str]:
    return list(dict.fromkeys(m.lower() for m in MENTION_RE.findall(text or "")))


def telegram_links(text: str) -> list[tuple[str, str]]:
    out = []
    for user, post in TG_LINK_RE.findall(text or ""):
        if user.lower() in TG_RESERVED:
            continue
        out.append((user.lower(), post))
    return out


def canonical_url(url: str) -> str:
    """Strip tracking params so the same link shared by many accounts matches."""
    try:
        p = urlparse(url.strip())
        host = p.netloc.lower().removeprefix("www.").removeprefix("m.").removeprefix("mobile.")
        if host in ("twitter.com", "x.com"):
            host = "x.com"
        yt = YT_ID_RE.search(url)
        if yt:
            return f"youtube.com/watch?v={yt.group(1)}"
        q = parse_qs(p.query)
        keep = {k: v for k, v in q.items() if not k.lower().startswith(("utm_", "fbclid", "gclid", "si", "s", "t", "ref", "igsh"))}
        query = "&".join(f"{k}={v[0]}" for k, v in sorted(keep.items()))
        return urlunparse(("", host, p.path.rstrip("/"), "", query, "")).lstrip("/")
    except Exception:
        return url


def parse_count(s: str | None) -> tuple[int | None, bool]:
    """'1.2K' -> (1200, True). Returns (value, approximate?)."""
    if s is None:
        return None, False
    s = s.strip().replace(",", "").upper()
    if not s:
        return None, False
    mult = 1
    if s.endswith("K"):
        mult, s = 1_000, s[:-1]
    elif s.endswith("M"):
        mult, s = 1_000_000, s[:-1]
    elif s.endswith("B"):
        mult, s = 1_000_000_000, s[:-1]
    try:
        return int(float(s) * mult), mult > 1
    except ValueError:
        return None, False


def topic_terms(topic: str, extra: list[str] | None = None) -> list[str]:
"""'#RelianceIndustries' -> ['#relianceindustries', 'relianceindustries', 'reliance industries']."""
    terms: list[str] = []
    for raw in [topic] + list(extra or []):
        raw = (raw or "").strip()
        if not raw:
            continue
        terms.append(raw.lower())
        bare = raw.lstrip("#@").strip()
        if bare.lower() not in terms:
            terms.append(bare.lower())
        split = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", bare).lower()
        if split != bare.lower() and split not in terms:
            terms.append(split)
    return list(dict.fromkeys(t for t in terms if t))


def matches_topic(text: str, terms: list[str]) -> bool:
    t = nfc(text).lower()
    tc = re.sub(r"[\s_]", "", t)
    for term in terms:
        term = term.lstrip("#@")
        if term in t or term.replace(" ", "") in tc:
            return True
    return False
