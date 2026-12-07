"""Text -> vectors.

Best: sentence-transformers multilingual model (understands meaning across
Malayalam / Hindi / English). Fallback (no install needed): character n-gram
TF-IDF + SVD, which still works well for near-duplicates and for Manglish,
because it compares spelling pieces instead of whole words.
"""
from __future__ import annotations

import logging

import numpy as np
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.preprocessing import normalize

log = logging.getLogger(__name__)
_MODEL = None
_MODEL_NAME = ""


def embed(texts: list[str], model_name: str = "paraphrase-multilingual-MiniLM-L12-v2") -> tuple[np.ndarray, str]:
    global _MODEL, _MODEL_NAME
    if not texts:
        return np.zeros((0, 1)), "none"
    try:
        from sentence_transformers import SentenceTransformer  # type: ignore

        if _MODEL is None or _MODEL_NAME != model_name:
            _MODEL = SentenceTransformer(model_name)
            _MODEL_NAME = model_name
        vecs = _MODEL.encode(texts, batch_size=64, show_progress_bar=False, normalize_embeddings=True)
        return np.asarray(vecs, dtype=np.float32), f"sentence-transformers:{model_name}"
    except Exception as exc:
        log.info("sentence-transformers unavailable (%s); using TF-IDF fallback", exc)
    return tfidf_vectors(texts), "tfidf-char-ngrams+svd"


def tfidf_vectors(texts: list[str], dims: int = 128) -> np.ndarray:
    vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=1, sublinear_tf=True, max_features=60000)
    X = vec.fit_transform(texts)
    k = min(dims, X.shape[1] - 1, X.shape[0] - 1)
    if k >= 2:
        X = TruncatedSVD(n_components=k, random_state=42).fit_transform(X)
        return normalize(X).astype(np.float32)
    return normalize(X.toarray()).astype(np.float32)


def char_tfidf_sparse(texts: list[str]):
    """Sparse char n-gram TF-IDF (L2-normalised) for exact-ish duplicate detection."""
    vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(4, 5), min_df=1, sublinear_tf=True)
    return vec.fit_transform(texts)
