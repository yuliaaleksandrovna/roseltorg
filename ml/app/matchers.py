"""
BM25 (TF-IDF) and OKPD2 matching against the procurement database.

Contract (consumed by scorer.py and main.py):

    bm25_match(query_text, top_n)  -> list[{"row_idx": int, "score": float}]
    okpd_match(product, top_n)     -> list[{"row_idx": int, "score": float}]
    procurement_df: pd.DataFrame   — reset_index(drop=True), has search_text column
"""

from __future__ import annotations

import logging
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from .okpd_mapper import OKPDMapper

logger = logging.getLogger(__name__)

_DATA_DIR = Path(__file__).parent.parent / "data"
_DATA_CSV = _DATA_DIR / "Закупки для интенсива_20260411_csv.csv"
_OKPD_FILE = _DATA_DIR / "okpd.xlsx"

# ---------------------------------------------------------------------------
# Load procurement data
# ---------------------------------------------------------------------------

def _load() -> pd.DataFrame:
    logger.info("Loading procurement CSV…")
    df = pd.read_csv(_DATA_CSV, sep=";", encoding="utf-8-sig", dtype=str).fillna("")
    df = df.loc[:, ~df.columns.str.startswith("Unnamed")]
    df = df.reset_index(drop=True)

    df["search_text"] = (
        df["unit_name"].fillna("")
        + " "
        + df["lot_subject"].fillna("")
        + " "
        + df["tags"].fillna("")
        + " "
        + df["procedure_name"].fillna("")
    ).str.strip()

    logger.info("Loaded %d procurement rows", len(df))
    return df


procurement_df: pd.DataFrame = _load()

# ---------------------------------------------------------------------------
# TF-IDF index for BM25-like text matching
# ---------------------------------------------------------------------------

logger.info("Building TF-IDF matrix…")
_tfidf = TfidfVectorizer(max_features=60_000, sublinear_tf=True)
_tfidf_matrix = _tfidf.fit_transform(procurement_df["search_text"])
logger.info("TF-IDF matrix ready: %s", _tfidf_matrix.shape)

# ---------------------------------------------------------------------------
# OKPD mapper + code index
# ---------------------------------------------------------------------------

logger.info("Loading OKPD2 reference…")
_okpd_mapper = OKPDMapper(_OKPD_FILE)

_okpd_index: dict[str, list[int]] = defaultdict(list)
for _i, _code in enumerate(procurement_df["unit_okpd_code"]):
    if _code:
        _okpd_index[_code.strip()].append(_i)
logger.info("OKPD index: %d unique codes", len(_okpd_index))


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def bm25_match(query_text: str, top_n: int = 50) -> list[dict]:
    """TF-IDF cosine similarity (approximates BM25 ranking)."""
    if not query_text.strip():
        return []

    qvec = _tfidf.transform([query_text])
    scores = cosine_similarity(qvec, _tfidf_matrix).flatten()

    # Only keep non-zero scores; partial sort is faster than full sort
    nonzero = np.flatnonzero(scores)
    if len(nonzero) == 0:
        return []

    k = min(top_n, len(nonzero))
    top_k_pos = nonzero[np.argpartition(scores[nonzero], -k)[-k:]]
    top_k_pos = top_k_pos[np.argsort(scores[top_k_pos])[::-1]]

    return [{"row_idx": int(i), "score": float(scores[i])} for i in top_k_pos]


def okpd_match(product: dict, top_n: int = 50) -> list[dict]:
    """Predict product OKPD code and find procurements with matching codes."""
    category = product.get("category", "")
    name = product.get("name", "")

    prediction = _okpd_mapper.match(category, name)
    if not prediction or prediction["score"] < 0.05:
        return []

    predicted_code = prediction["okpd_code"].strip()
    confidence = prediction["score"]

    results: list[dict] = []
    for code, indices in _okpd_index.items():
        hierarchy = _okpd_hierarchy_score(predicted_code, code)
        if hierarchy <= 0:
            continue
        score = hierarchy * confidence
        for idx in indices:
            results.append({"row_idx": idx, "score": score})

    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:top_n]


def _okpd_hierarchy_score(predicted: str, actual: str) -> float:
    """
    Score based on OKPD2 hierarchy match depth.

    1.0 — exact match
    0.7 — 4-digit group match  (e.g. "26.20")
    0.4 — 2-digit class match  (e.g. "26")
    0.0 — no match
    """
    p = predicted.replace(".", "").replace(" ", "")
    a = actual.replace(".", "").replace(" ", "")

    if not p or not a:
        return 0.0
    if p == a:
        return 1.0
    if len(p) >= 4 and len(a) >= 4 and p[:4] == a[:4]:
        return 0.7
    if len(p) >= 2 and len(a) >= 2 and p[:2] == a[:2]:
        return 0.4
    return 0.0
