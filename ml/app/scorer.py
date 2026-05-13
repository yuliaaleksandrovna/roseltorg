from __future__ import annotations

from dataclasses import dataclass

W_OKPD = 0.35
W_BM25 = 0.35
W_SEMANTIC = 0.30

THRESHOLD_HIGH = 0.65
THRESHOLD_MEDIUM = 0.40


@dataclass(frozen=True)
class FusedScore:
    okpd: float
    bm25: float
    semantic: float
    final: float
    relevance: str  # "high" | "medium" | "low"


def _normalize_bm25_batch(scores: dict[int, float]) -> dict[int, float]:
    """Min-max normalise BM25 scores within the candidate set."""
    if not scores:
        return {}
    lo, hi = min(scores.values()), max(scores.values())
    if hi - lo < 1e-9:
        return {k: 0.5 for k in scores}
    return {k: (v - lo) / (hi - lo) for k, v in scores.items()}


def fuse(okpd: float, bm25_norm: float, semantic: float) -> FusedScore:
    sem = max(0.0, min(1.0, semantic))
    final = round(min(1.0, W_OKPD * okpd + W_BM25 * bm25_norm + W_SEMANTIC * sem), 4)

    if final >= THRESHOLD_HIGH:
        relevance = "high"
    elif final >= THRESHOLD_MEDIUM:
        relevance = "medium"
    else:
        relevance = "low"

    return FusedScore(
        okpd=round(okpd, 4),
        bm25=round(bm25_norm, 4),
        semantic=round(sem, 4),
        final=final,
        relevance=relevance,
    )


def merge_candidates(
    bm25_raw: list[dict],
    okpd_raw: list[dict],
    sem_indices: list[int],
    sem_scores: list[float],
) -> list[dict]:
    """
    Union candidates from all three matchers and compute fused scores.

    Returns list of dicts sorted descending by final score.
    Each dict: {row_idx, fused: FusedScore}
    """
    bm25_map: dict[int, float] = {r["row_idx"]: r["score"] for r in bm25_raw}
    okpd_map: dict[int, float] = {r["row_idx"]: r["score"] for r in okpd_raw}
    sem_map: dict[int, float] = dict(zip(sem_indices, sem_scores))

    bm25_norm = _normalize_bm25_batch(bm25_map)

    all_ids = set(bm25_map) | set(okpd_map) | set(sem_map)
    results = []
    for idx in all_ids:
        fused = fuse(
            okpd=okpd_map.get(idx, 0.0),
            bm25_norm=bm25_norm.get(idx, 0.0),
            semantic=sem_map.get(idx, 0.0),
        )
        results.append({"row_idx": idx, "fused": fused})

    results.sort(key=lambda x: x["fused"].final, reverse=True)
    return results
