from datetime import datetime, timedelta, timezone

from analysis import claimcheck, misinfo_check, mlmodels
from core.config import Settings
from core.schema import Post

T = datetime(2026, 11, 5, 8, tzinfo=timezone.utc)


def _post(i, text, handle="user", plat="x"):
    p = Post(plat, str(i), f"https://x.com/{handle}/status/{i}", T + timedelta(minutes=i), text, str(i), handle, handle)
    p.narrative_id = 0
    return p


def _narr():
    return [{"id": 0, "label": "Robbery", "size": 3, "main_claim": "Robbers took Rs 50 crore from the bank in Kochi",
             "keywords": ["robbery"], "representative": [], "details": {"figures": [], "conflicts": []}}]


def test_trusted_file_parsing(tmp_path):
    f = tmp_path / "t.txt"
    f.write_text("# comment\nx:@KeralaPolice\ntelegram:pib_india\nsite:www.thehindu.com\nfeed:https://a.org/feed\n", encoding="utf-8")
    t = misinfo_check.load_trusted(["someofficial"], path=f)
    assert ("x", "keralapolice") in t["accounts"] and ("telegram", "pib_india") in t["accounts"]
    assert ("x", "someofficial") in t["accounts"]
    assert t["sites"] == ["thehindu.com"] and t["feeds"] == ["https://a.org/feed"]


def test_nli_contradiction_from_official_post(monkeypatch):
    posts = [_post(i, "Robbers took Rs 50 crore from the bank in Kochi!") for i in range(3)]
    official = [_post(99, "Bank robbery in Kochi: police say Rs 5 lakh was taken, robbers arrested.", handle="citypolice")]
    monkeypatch.setattr(claimcheck, "gather_evidence", lambda *a, **k: ([], []))
    monkeypatch.setattr(mlmodels, "nli", lambda pairs, model, **k: [{"entailment": 0.02, "neutral": 0.08, "contradiction": 0.9}] * len(pairs))
    trusted = {"accounts": [("x", "citypolice")], "sites": [], "feeds": []}
    out = misinfo_check.check(posts, _narr(), "bank robbery", Settings(), trusted, official)
    c = out["claims"][0]
    assert c["result"] == "contradicted"
    assert any("NLI" in b for b in c["checked_by"])
    assert c["evidence"][0]["stance"] == "contradicts" and c["posts_total"] == 3 and len(c["posts"]) == 3


def test_fact_check_feed_match(monkeypatch):
    posts = [_post(i, "Robbers took Rs 50 crore from the bank in Kochi") for i in range(3)]
    monkeypatch.setattr(claimcheck, "gather_evidence", lambda *a, **k: ([], []))
    monkeypatch.setattr(misinfo_check, "fetch_feeds", lambda feeds, *a, **k: [
        {"kind": "fact-check", "title": "Fact Check: Viral claim that robbers took Rs 50 crore from Kochi bank is false",
         "summary": "", "url": "https://fc.example/1", "source": "fc.example", "date": "", "rating": "False"}])
    out = misinfo_check.check(posts, _narr(), "bank robbery", Settings(), {"accounts": [], "sites": [], "feeds": ["x"]},
                              use_ml=False)
    c = out["claims"][0]
    assert c["result"] == "contradicted" and c["fact_checks"][0]["publisher"] == "fc.example"


def test_no_evidence_and_opinion(monkeypatch):
    posts = [_post(i, "Robbers took Rs 50 crore") for i in range(3)]
    monkeypatch.setattr(claimcheck, "gather_evidence", lambda *a, **k: ([], []))
    n = _narr()
    out = misinfo_check.check(posts, n, "bank robbery", Settings(), {"accounts": [], "sites": [], "feeds": []}, use_ml=False)
    assert out["claims"][0]["result"] == "no_evidence"
    n[0]["check_worthy"] = False
    out = misinfo_check.check(posts, n, "bank robbery", Settings(), {"accounts": [], "sites": [], "feeds": []}, use_ml=False)
    assert out["claims"][0]["result"] == "opinion"


def test_rating_words():
    assert misinfo_check.rating_from_text("Fact Check: Old video shared as recent") == "Old Video"
    assert misinfo_check._is_false_rating("Misleading") and not misinfo_check._is_false_rating("")
