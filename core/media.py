"""Downloads images and computes perceptual hashes (pHash) to spot reused photos.

Uses the `imagehash` library when installed; otherwise a built-in DCT pHash
(same idea: resize -> grayscale -> DCT -> compare to median -> 64-bit hash).
"""
from __future__ import annotations

import hashlib
import io
import logging
from pathlib import Path

import numpy as np
from PIL import Image

from . import cache
from .config import MEDIA_DIR

log = logging.getLogger(__name__)

try:
    import imagehash  # type: ignore

    HAVE_IMAGEHASH = True
except Exception:  # pragma: no cover
    HAVE_IMAGEHASH = False

DEFAULT_AVATAR_MARKERS = ("default_profile", "default_avatar", "/default.jpg", "no_avatar", "s88-c-k-c0x00ffffff-no-rj-mo")


def _dct2(a: np.ndarray) -> np.ndarray:
    from scipy.fft import dct

    return dct(dct(a, axis=0, norm="ortho"), axis=1, norm="ortho")


def phash_image(img: Image.Image) -> str:
    if HAVE_IMAGEHASH:
        return str(imagehash.phash(img))
    g = np.asarray(img.convert("L").resize((32, 32), Image.LANCZOS), dtype=float)
    low = _dct2(g)[:8, :8]
    med = np.median(low.flatten()[1:])
    bits = (low > med).flatten()
    return "".join("%x" % int("".join("1" if b else "0" for b in bits[i:i + 4]), 2) for i in range(0, 64, 4))


def hamming(h1: str, h2: str) -> int:
    if not h1 or not h2 or len(h1) != len(h2):
        return 64
    return bin(int(h1, 16) ^ int(h2, 16)).count("1")


def image_is_flat(img: Image.Image) -> bool:
    """Plain single-colour images (typical default avatars) should never count as 'reused photos'."""
    g = np.asarray(img.convert("L").resize((32, 32)), dtype=float)
    return float(g.std()) < 6.0


def is_default_avatar_url(url: str) -> bool:
    u = (url or "").lower()
    return any(m in u for m in DEFAULT_AVATAR_MARKERS)


def fetch_and_hash(url: str, client=None) -> tuple[str, str]:
    """Returns (phash, local_path). Empty phash on failure or for default/flat images."""
    if not url or is_default_avatar_url(url):
        return "", ""
    hit = cache.hash_get(url)
    if hit:
        return hit[0], hit[1]
    data: bytes | None = None
    if url.startswith("file://") or Path(url).exists():
        p = Path(url.replace("file://", ""))
        data = p.read_bytes() if p.exists() else None
    elif client is not None:
        data = client.get_bytes(url)
    if not data:
        return "", ""
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception:
        return "", ""
    name = hashlib.sha1(url.encode()).hexdigest()[:20] + ".jpg"
    path = MEDIA_DIR / name
    try:
        img.convert("RGB").save(path, "JPEG", quality=85)
    except Exception:
        path = Path("")
    ph = "" if image_is_flat(img) else phash_image(img)
    cache.hash_set(url, ph, str(path))
    return ph, str(path)
