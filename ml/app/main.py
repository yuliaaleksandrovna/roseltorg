from __future__ import annotations

import io
import logging
import os
import time
from contextlib import asynccontextmanager
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from .embedder import INDEX_PATH, QwenEmbedder
from .matchers import bm25_match, okpd_match, procurement_df, _okpd_hierarchy_score
from .okpd_mapper import OKPDMapper
from .schemas import (
    FeedbackRequest,
    FeedbackResponse,
    MatchResponse,
    MatchScores,
    MatchSummary,
    ProcurementMatch,
    ProductInput,
    ProductResult,
    StatsResponse,
)
from .scorer import fuse, merge_candidates

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).parent.parent / "data"
DATA_CSV = DATA_DIR / "Закупки для интенсива_20260411_csv.csv"
OKPD_FILE = DATA_DIR / "okpd.xlsx"

BACKEND_URL = os.getenv("BACKEND_URL", "http://backend:8000")
DEFAULT_TOP_N = 5
CANDIDATE_POOL = 50

_embedder: QwenEmbedder | None = None
_stats_cache: dict | None = None
_okpd_mapper: OKPDMapper | None = None

# Mapping: procurement_id (pn_lot) → list of row indices in procurement_df
_procurement_id_to_rows: dict[str, list[int]] = defaultdict(list)


def _build_stats(df: pd.DataFrame, embedder: QwenEmbedder) -> dict:
    date_col = pd.to_datetime(df["publish_date"], errors="coerce")

    top_okpd = (
        df["unit_okpd_code"]
        .dropna()
        .str[:2]
        .value_counts()
        .head(10)
        .reset_index()
        .rename(columns={"unit_okpd_code": "code", "count": "count"})
        .to_dict("records")
    )
    top_platforms = (
        df["platform_brief"]
        .value_counts()
        .head(5)
        .reset_index()
        .rename(columns={"platform_brief": "name", "count": "count"})
        .to_dict("records")
    )

    return {
        "total_procurements": len(df),
        "date_range": {
            "min": str(date_col.min().date()) if not date_col.isna().all() else "unknown",
            "max": str(date_col.max().date()) if not date_col.isna().all() else "unknown",
        },
        "top_okpd_sections": top_okpd,
        "top_platforms": top_platforms,
        "index_cached": INDEX_PATH.exists(),
        "index_size": embedder.index.ntotal if embedder.index else 0,
    }


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _embedder, _stats_cache, _okpd_mapper

    logger.info("=== ML Service startup ===")

    # Build procurement_id → row_idx mapping
    for idx, pid in enumerate(procurement_df["pn_lot"]):
        if pid:
            _procurement_id_to_rows[str(pid).strip()].append(idx)
    logger.info("Procurement ID mapping: %d unique IDs", len(_procurement_id_to_rows))

    # OKPD mapper for re-ranking
    _okpd_mapper = OKPDMapper(OKPD_FILE)

    # Semantic embedder + FAISS index
    _embedder = QwenEmbedder()
    _embedder.preload()

    data_mtime = DATA_CSV.stat().st_mtime
    texts = procurement_df["search_text"].tolist()
    _embedder.build_or_load_index(texts, data_mtime)

    _stats_cache = _build_stats(procurement_df, _embedder)

    logger.info("=== ML Service ready ===")
    yield


app = FastAPI(
    title="ML Matching Service",
    version="1.0.0",
    root_path="/api/ml",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://roseltorg.misis-team.ru",
        "http://localhost:3000",
    ],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Health / info
# ---------------------------------------------------------------------------

@app.get("/")
async def root():
    return {"message": "ML Matching Service", "service": "ml"}


@app.get("/health")
async def health():
    index_ready = _embedder is not None and _embedder.index is not None
    return {"status": "healthy" if index_ready else "starting", "index_ready": index_ready}


@app.get("/stats", response_model=StatsResponse)
async def get_stats():
    if _stats_cache is None:
        raise HTTPException(status_code=503, detail="Service starting up")
    return StatsResponse(**_stats_cache)


# ---------------------------------------------------------------------------
# POST /rerank — contract endpoint (JSON in → JSON out)
# Backend sends BM25 candidates, ML re-ranks with semantic + OKPD
# ---------------------------------------------------------------------------

def _rerank_results(payload: MatchResponse) -> MatchResponse:
    """Core re-ranking logic shared by /rerank and potentially /match."""
    if _embedder is None or _embedder.index is None:
        raise HTTPException(status_code=503, detail="Index not ready")

    t_start = time.perf_counter()

    # Batch-encode all product queries for semantic scoring
    query_texts = [
        f"{r.product.category} {r.product.name} {r.product.characteristics}".strip()
        for r in payload.results
    ]

    query_embeddings = _embedder.encode_queries(query_texts)
    # FAISS search: for each query get top-K semantic candidates
    sem_scores_mat, sem_indices_mat = _embedder.search(query_embeddings, CANDIDATE_POOL)

    new_results: list[ProductResult] = []

    for i, product_result in enumerate(payload.results):
        product = product_result.product

        # Build semantic score lookup: row_idx → score
        sem_map: dict[int, float] = {}
        for idx, score in zip(sem_indices_mat[i].tolist(), sem_scores_mat[i].tolist()):
            if idx >= 0:  # FAISS returns -1 for padding
                sem_map[idx] = score

        # Predict OKPD code for this product
        okpd_prediction = None
        if _okpd_mapper:
            okpd_prediction = _okpd_mapper.match(product.category, product.name)

        reranked_matches: list[ProcurementMatch] = []

        for match in product_result.matches:
            bm25_score = match.scores.bm25

            # Semantic score: look up by procurement_id → row_idx → FAISS
            semantic_score = 0.0
            row_indices = _procurement_id_to_rows.get(match.procurement_id.strip(), [])
            for ridx in row_indices:
                if ridx in sem_map:
                    semantic_score = max(semantic_score, sem_map[ridx])
                    break

            # If not found in FAISS top-K, compute directly from FAISS index
            if semantic_score == 0.0 and row_indices and _embedder.index is not None:
                for ridx in row_indices:
                    if ridx < _embedder.index.ntotal:
                        doc_emb = _embedder.index.reconstruct(ridx).reshape(1, -1)
                        q_emb = query_embeddings[i].reshape(1, -1)
                        semantic_score = max(
                            semantic_score,
                            float(np.dot(q_emb, doc_emb.T)[0, 0]),
                        )
                        break

            # OKPD score: compare predicted code with candidate's code
            okpd_score = 0.0
            if okpd_prediction and okpd_prediction["score"] >= 0.05:
                hierarchy = _okpd_hierarchy_score(
                    okpd_prediction["okpd_code"], match.okpd_code
                )
                okpd_score = hierarchy * okpd_prediction["score"]

            # Fuse scores
            fused = fuse(okpd=okpd_score, bm25_norm=bm25_score, semantic=semantic_score)

            reranked_matches.append(match.model_copy(update={
                "scores": MatchScores(
                    okpd=fused.okpd,
                    bm25=fused.bm25,
                    semantic=fused.semantic,
                    final=fused.final,
                ),
                "relevance": fused.relevance,
            }))

        # Sort by final score descending
        reranked_matches.sort(key=lambda m: m.scores.final, reverse=True)

        new_results.append(ProductResult(
            product=product,
            matches=reranked_matches,
        ))

    processing_time = round(time.perf_counter() - t_start, 2)

    # Recompute summary
    matched = sum(
        1 for r in new_results
        if any(m.relevance in ("high", "medium") for m in r.matches)
    )
    all_scores = [m.scores.final for r in new_results for m in r.matches]
    avg_score = round(sum(all_scores) / len(all_scores), 4) if all_scores else 0.0

    return MatchResponse(
        summary=MatchSummary(
            total_products=len(new_results),
            matched=matched,
            unmatched=len(new_results) - matched,
            avg_score=avg_score,
            processing_time_sec=processing_time,
        ),
        results=new_results,
    )


@app.post("/rerank", response_model=MatchResponse)
async def rerank(payload: MatchResponse):
    """Re-rank BM25 candidates with semantic + OKPD scores (backend contract)."""
    return _rerank_results(payload)


# Also accept POST on root for backends that call ML_SERVICE_URL directly
@app.post("/", response_model=MatchResponse)
async def rerank_root(payload: MatchResponse):
    """Same as /rerank — for ML_SERVICE_URL compatibility."""
    return _rerank_results(payload)


# ---------------------------------------------------------------------------
# POST /match — CSV upload (direct testing / frontend)
# ---------------------------------------------------------------------------

@app.post("/match", response_model=MatchResponse)
async def match(
    file: UploadFile = File(...),
    top_n: int = DEFAULT_TOP_N,
):
    if _embedder is None or _embedder.index is None:
        raise HTTPException(status_code=503, detail="Index not ready")

    raw = await file.read()
    try:
        df_seller = pd.read_csv(
            io.BytesIO(raw), sep=";", encoding="utf-8-sig", dtype=str
        ).fillna("")
        df_seller.columns = df_seller.columns.str.strip()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"CSV parse error: {exc}")

    required = {"id", "Категория", "Наименование"}
    missing = required - set(df_seller.columns)
    if missing:
        raise HTTPException(
            status_code=422,
            detail=f"Missing columns: {missing}. Got: {list(df_seller.columns)}",
        )

    t_start = time.perf_counter()

    products = [
        ProductInput(
            id=str(row["id"]),
            product_id=str(row["id"]) if row["id"] else f"row-{idx}",
            category=row.get("Категория", ""),
            name=row.get("Наименование", "").strip(),
            characteristics=row.get("Характеристики", ""),
        )
        for idx, row in df_seller.iterrows()
    ]

    query_texts = [
        f"{p.category} {p.name} {p.characteristics}".strip()
        for p in products
    ]

    # Batch encode all queries, then batch FAISS search
    query_embeddings = _embedder.encode_queries(query_texts)
    sem_scores_mat, sem_indices_mat = _embedder.search(query_embeddings, CANDIDATE_POOL)

    results: list[ProductResult] = []

    for i, (product, query_text) in enumerate(zip(products, query_texts)):
        bm25_raw = bm25_match(query_text, CANDIDATE_POOL)
        okpd_raw = okpd_match(product.model_dump(), CANDIDATE_POOL)

        candidates = merge_candidates(
            bm25_raw=bm25_raw,
            okpd_raw=okpd_raw,
            sem_indices=sem_indices_mat[i].tolist(),
            sem_scores=sem_scores_mat[i].tolist(),
        )

        matches: list[ProcurementMatch] = []
        for c in candidates[:top_n]:
            row = procurement_df.iloc[c["row_idx"]]
            f = c["fused"]
            matches.append(ProcurementMatch(
                procurement_id=str(row.get("pn_lot", "")),
                platform=str(row.get("platform_brief", "")),
                publish_date=str(row.get("publish_date", "")),
                procedure_name=str(row.get("procedure_name", "")),
                lot_subject=str(row.get("lot_subject", "")),
                unit_name=str(row.get("unit_name", "")),
                okpd_code=str(row.get("unit_okpd_code", "")),
                scores=MatchScores(
                    okpd=f.okpd,
                    bm25=f.bm25,
                    semantic=f.semantic,
                    final=f.final,
                ),
                relevance=f.relevance,
            ))

        results.append(ProductResult(product=product, matches=matches))

    processing_time = round(time.perf_counter() - t_start, 2)

    matched = sum(
        1 for r in results
        if any(m.relevance in ("high", "medium") for m in r.matches)
    )
    all_scores = [m.scores.final for r in results for m in r.matches]
    avg_score = round(sum(all_scores) / len(all_scores), 4) if all_scores else 0.0

    return MatchResponse(
        summary=MatchSummary(
            total_products=len(products),
            matched=matched,
            unmatched=len(products) - matched,
            avg_score=avg_score,
            processing_time_sec=processing_time,
        ),
        results=results,
    )


# ---------------------------------------------------------------------------
# POST /feedback
# ---------------------------------------------------------------------------

@app.post("/feedback", response_model=FeedbackResponse)
async def feedback(req: FeedbackRequest):
    try:
        import httpx
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.post(
                f"{BACKEND_URL}/api/feedback",
                json=req.model_dump(),
            )
    except Exception as exc:
        logger.warning("Could not forward feedback to backend: %s", exc)

    return FeedbackResponse(status="ok")
