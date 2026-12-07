from PIL import Image, ImageDraw

from analysis import media_check


class FakeAI:
    available = True

    def ask_json(self, prompt, images=None, max_tokens=0):
        assert images and isinstance(images[0], bytes)
        return {"ai_or_edited": "high", "signs": ["mouth area blurred"], "person_shown": "Acme CEO (fictional)",
                "promotes": "investment app", "text_in_image": "Earn 50,000 daily", "summary": "Likely a deepfake promo."}


def test_media_check_with_ai(tmp_path):
    img = Image.new("RGB", (300, 300), (200, 120, 40))
    ImageDraw.Draw(img).rectangle([50, 50, 200, 200], fill=(20, 40, 220))
    p = tmp_path / "reel.jpg"
    img.save(p)
    res = media_check.check_media([{"image": str(p), "post_url": "https://x.com/a/status/1", "account": "a", "text": "invest now"}], FakeAI())
    assert res[0]["level"] == "high" and res[0]["verdict"].startswith("Misleading image") and res[0]["promotes"] == "investment app"
    assert res[0]["ela"] is not None