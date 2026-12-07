"""Small helpers for the image part of the misinformation check."""
from __future__ import annotations

from urllib.parse import quote


def reverse_search_links(image_url: str) -> dict:
    """Links that open a reverse image search, to find where (and when) a picture first appeared."""
    if not image_url.startswith("http"):
        return {}
    q = quote(image_url, safe="")
    return {"Google Lens": f"https://lens.google.com/uploadbyurl?url={q}",
            "TinEye": f"https://tineye.com/search?url={q}",
            "Yandex": f"https://yandex.com/images/search?rpt=imageview&url={q}"}
