from datetime import datetime, timezone

from analysis import translate
from core.schema import Post

T = datetime(2026, 12, 5, 6, tzinfo=timezone.utc)


class FakeAI:
    available = True
    model_used = "fake"

    def ask_json(self, prompt):
        import json
        items = json.loads(prompt.rsplit("\n\n", 1)[1])
        return {"items": [{"i": it["i"], "language": "Hindi", "english": f"EN: {it['i']}"} for it in items]}


def test_translate_result_english_first():
    posts = [Post("youtube", "a", "https://y/a", T, "आयुष्मान कार्ड अब सिर्फ सरकारी अस्पताल में चलेगा", "UC1", "@h"),
             Post("x", "b", "https://x/b", T, "Ayushman card valid in private hospitals too", "1", "u")]
    for p in posts:
        p.narrative_id = 0
    nars = [{"id": 0, "label": "आयुष्मान / कार्ड", "representative": [{"post_id": "a", "platform": "youtube", "url": "https://y/a", "text": posts[0].text}]}]
    origins = [{"narrative_id": 0, "label": "x", "earliest_observed": {"url": "https://y/a", "text": posts[0].text}, "first_pushers": []}]
    info = translate.translate_result(posts, nars, origins, FakeAI())
    assert posts[0].extra["text_en"].startswith("EN:") and "text_en" not in posts[1].extra  # English post untouched
    assert nars[0]["representative"][0]["text_en"] and origins[0]["earliest_observed"]["lang_name"] == "Hindi"
    assert nars[0]["label"].startswith("EN:") and nars[0]["label_original"] == "आयुष्मान / कार्ड"
    assert info["translated"] == 1
    assert translate.needs_translation("ਗੱਦੂਦਾ ਹੋਣ 'ਤੇ ਪੇਟ") and not translate.needs_translation("Hello world, this is English")
