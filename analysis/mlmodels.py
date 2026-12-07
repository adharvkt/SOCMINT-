"""Free, offline machine-learning models used by the misinformation check.

  * NLI (natural language inference), multilingual mDeBERTa-XNLI:
      given EVIDENCE (an official post or news report) and a CLAIM from social media, it answers
      "supports" / "contradicts" / "not enough info". Works across ~100 languages (a post in one language vs news in another).
  * CLIP: puts an image and a sentence in the same space, so we can see whether a photo
      plausibly shows what the post says it shows.

Both are downloaded once from HuggingFace (cached in ~/.cache/huggingface) and then run on the CPU.
If the libraries are missing or the download fails, every function returns None and the rest of the
tool keeps working (fact-check matching, numbers check, Gemini).
"""
from __future__ import annotations

import io
import logging
import threading

log = logging.getLogger(__name__)
_lock = threading.Lock()
_nli = {"name": None, "obj": None, "error": ""}
_clip = {"name": None, "obj": None, "error": ""}


# ------------------------------------------------------------------------------------------------ NLI
def _load_nli(name: str):
    with _lock:
        if _nli["name"] == name and (_nli["obj"] is not None or _nli["error"]):
            return _nli["obj"]
        _nli.update(name=name, obj=None, error="")
        try:
            import torch  # noqa: F401
            from transformers import AutoModelForSequenceClassification, AutoTokenizer

            tok = AutoTokenizer.from_pretrained(name)
            model = AutoModelForSequenceClassification.from_pretrained(name)
            model.eval()
            labels = {i: l.lower() for i, l in model.config.id2label.items()}
            _nli["obj"] = (tok, model, labels)
        except Exception as exc:  # missing library, no internet on first use ...
            _nli["error"] = f"{type(exc).__name__}: {exc}"[:300]
            log.warning("NLI model not available: %s", _nli["error"])
        return _nli["obj"]


def nli(pairs: list[tuple[str, str]], model_name: str, batch: int = 8) -> list[dict] | None:
    """pairs = [(evidence, claim), ...] -> [{"entailment": p, "neutral": p, "contradiction": p}, ...]"""
    obj = _load_nli(model_name)
    if obj is None or not pairs:
        return None if obj is None else []
    import torch

    tok, model, labels = obj
    out: list[dict] = []
    for i in range(0, len(pairs), batch):
        chunk = pairs[i:i + batch]
        enc = tok([p[0][:1500] for p in chunk], [p[1][:500] for p in chunk], truncation=True, max_length=384,
                  padding=True, return_tensors="pt")
        with torch.no_grad():
            probs = torch.softmax(model(**enc).logits, dim=-1).tolist()
        for row in probs:
            d = {"entailment": 0.0, "neutral": 0.0, "contradiction": 0.0}
            for j, p in enumerate(row):
                lab = labels.get(j, "")
                key = "entailment" if lab.startswith("entail") else "contradiction" if lab.startswith("contra") else "neutral"
                d[key] += float(p)
            out.append(d)
    return out


def stance(scores: dict, strong: float = 0.7) -> str:
    """Turns the model's probabilities into a plain word (no numbers are shown to the user)."""
    if scores["contradiction"] >= strong and scores["contradiction"] > scores["entailment"]:
        return "contradicts"
    if scores["entailment"] >= strong and scores["entailment"] > scores["contradiction"]:
        return "supports"
    return "related"


# ------------------------------------------------------------------------------------------------ CLIP
def _load_clip(name: str):
    with _lock:
        if _clip["name"] == name and (_clip["obj"] is not None or _clip["error"]):
            return _clip["obj"]
        _clip.update(name=name, obj=None, error="")
        try:
            from sentence_transformers import SentenceTransformer

            _clip["obj"] = SentenceTransformer(name)
        except Exception as exc:
            _clip["error"] = f"{type(exc).__name__}: {exc}"[:300]
            log.warning("CLIP model not available: %s", _clip["error"])
        return _clip["obj"]


def image_text_match(images: list[bytes], texts: list[str], model_name: str) -> list[float] | None:
    """Cosine similarity between each image and its text (English). Typical matching pairs: 0.25-0.35."""
    model = _load_clip(model_name)
    if model is None or not images:
        return None
    from PIL import Image

    pil = []
    for raw in images:
        try:
            pil.append(Image.open(io.BytesIO(raw)).convert("RGB"))
        except Exception:
            pil.append(None)
    ok = [i for i, p in enumerate(pil) if p is not None]
    out = [None] * len(images)
    if not ok:
        return out
    iv = model.encode([pil[i] for i in ok], normalize_embeddings=True)
    tv = model.encode([texts[i][:300] for i in ok], normalize_embeddings=True)
    for k, i in enumerate(ok):
        out[i] = float((iv[k] * tv[k]).sum())
    return out


# ------------------------------------------------------------------------------------------------ health
def health(model_name: str, kind: str) -> tuple[bool, str]:
    """Checks that the library is installed and the model loads (downloads it the first time)."""
    if kind == "nli":
        try:
            import transformers  # noqa: F401
        except Exception:
            return False, "Not installed. Run: pip install -r requirements.txt"
        r = nli([("The bank was robbed of 5 lakh rupees on Monday.", "Thieves took 50 crore rupees from the bank.")], model_name)
        if r is None:
            return False, "Could not load the model: " + _nli["error"]
        return True, f"Loaded {model_name.split('/')[-1]}. Test: 'robbed of 5 lakh' vs '50 crore' -> {stance(r[0], 0.5)}"
    try:
        import sentence_transformers  # noqa: F401
    except Exception:
        return False, "Not installed. Run: pip install -r requirements.txt"
    if _load_clip(model_name) is None:
        return False, "Could not load the model: " + _clip["error"]
    return True, f"Loaded {model_name}"
