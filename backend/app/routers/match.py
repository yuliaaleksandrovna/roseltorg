import asyncio
import csv
import io
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Awaitable

import asyncpg
import httpx
from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from ..database import get_pool

router = APIRouter()


# ── Scoring helpers ───────────────────────────────────────────────────────────


def _semantic_mock(query: str, proc: dict) -> float:
    q_words = set(query.lower().split())
    doc = " ".join(
        filter(None, [
            proc.get("lot_subject") or "",
            proc.get("procedure_name") or "",
            proc.get("unit_name") or "",
        ])
    ).lower()
    d_words = set(doc.split())
    if not q_words or not d_words:
        return 0.0
    return min(len(q_words & d_words) / len(q_words), 1.0)


def _okpd_score(proc: dict) -> float:
    code = proc.get("unit_okpd_code") or ""
    return 0.5 if code.strip() else 0.0


def _relevance_label(score: float) -> str:
    if score >= 0.7:
        return "high"
    if score >= 0.4:
        return "medium"
    return "low"


def _product_key(product: dict, index: int) -> str:
    pid = (product.get("id") or "").strip()
    if pid:
        return str(pid)
    return f"row-{index}"


# ── FTS search ────────────────────────────────────────────────────────────────

_AND_SQL = """
    SELECT
        id, platform_brief, publish_date, platform_number, lot_number,
        procedure_name, lot_subject, unit_name, unit_okpd_code,
        ts_rank(
            to_tsvector('russian',
                coalesce(lot_subject, '')    || ' ' ||
                coalesce(procedure_name, '') || ' ' ||
                coalesce(unit_name, '')      || ' ' ||
                coalesce(tags, '')
            ),
            plainto_tsquery('russian', $1)
        ) AS bm25_raw
    FROM procurement
    WHERE to_tsvector('russian',
        coalesce(lot_subject, '')    || ' ' ||
        coalesce(procedure_name, '') || ' ' ||
        coalesce(unit_name, '')      || ' ' ||
        coalesce(tags, '')
    ) @@ plainto_tsquery('russian', $1)
    ORDER BY bm25_raw DESC
    LIMIT $2
"""

_OR_SQL = """
    SELECT
        id, platform_brief, publish_date, platform_number, lot_number,
        procedure_name, lot_subject, unit_name, unit_okpd_code,
        ts_rank(
            to_tsvector('russian',
                coalesce(lot_subject, '')    || ' ' ||
                coalesce(procedure_name, '') || ' ' ||
                coalesce(unit_name, '')      || ' ' ||
                coalesce(tags, '')
            ),
            websearch_to_tsquery('russian', $1)
        ) AS bm25_raw
    FROM procurement
    WHERE to_tsvector('russian',
        coalesce(lot_subject, '')    || ' ' ||
        coalesce(procedure_name, '') || ' ' ||
        coalesce(unit_name, '')      || ' ' ||
        coalesce(tags, '')
    ) @@ websearch_to_tsquery('russian', $1)
    ORDER BY bm25_raw DESC
    LIMIT $2
"""


async def _search_one(pool: asyncpg.Pool, query_text: str, limit: int) -> list[dict]:
    words = sorted(
        (w for w in query_text.split() if len(w) >= 3),
        key=len, reverse=True,
    )[:3]
    or_query = " OR ".join(words) if words else query_text

    async with pool.acquire() as conn:
        try:
            rows = await conn.fetch(_AND_SQL, query_text, limit)
            if rows:
                return [dict(r) for r in rows]
            rows = await conn.fetch(_OR_SQL, or_query, limit)
            return [dict(r) for r in rows]
        except Exception:
            return []


# ── Parse + match core ────────────────────────────────────────────────────────


def parse_products_csv(raw: bytes) -> list[dict]:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1251", errors="replace")

    reader = csv.DictReader(io.StringIO(text), delimiter=";")
    if reader.fieldnames:
        reader.fieldnames = [f.strip() for f in reader.fieldnames]
    products = [
        {k.strip(): v for k, v in row.items() if k is not None}
        for row in reader
        if any(row.values())
    ]
    return products


async def run_match_from_csv(
    raw: bytes,
    top_n: int = 5,
    min_score: float = 0.3,
    phase_callback: Callable[[str, str], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """
    Full pipeline: parse CSV → FTS search → optional ML hook (see _apply_ml_service).
    phase_callback(phase_id, human_message) for job status updates.
    """
    async def _phase(phase_id: str, msg: str) -> None:
        if phase_callback:
            await phase_callback(phase_id, msg)

    await _phase("parsing", "Чтение и разбор номенклатуры…")

    products = parse_products_csv(raw)
    if not products:
        raise ValueError("CSV is empty or unreadable")

    await _phase("searching", "Поиск релевантных закупок в базе…")

    queries: list[str] = []
    for product in products:
        name = (product.get("Наименование") or "").strip()
        category = (product.get("Категория") or "").strip()
        queries.append(f"{name} {category}".strip())

    pool = await get_pool()
    start = time.perf_counter()

    unique_queries = list(dict.fromkeys(q for q in queries if q))
    limit = top_n * 3

    sem = asyncio.Semaphore(15)

    async def _bounded(q: str) -> tuple[str, list[dict]]:
        async with sem:
            return q, await _search_one(pool, q, limit)

    cache_pairs = await asyncio.gather(*(_bounded(q) for q in unique_queries))
    cache: dict[str, list[dict]] = dict(cache_pairs)
    cache[""] = []

    results = []
    matched_count = 0
    score_sum = 0.0

    for idx, (product, query) in enumerate(zip(products, queries)):
        name = (product.get("Наименование") or "").strip()
        category = (product.get("Категория") or "").strip()
        chars = (product.get("Характеристики") or "").strip()
        pkey = _product_key(product, idx)

        product_out = {
            "id": product.get("id"),
            "product_id": pkey,
            "category": category,
            "name": name,
            "characteristics": chars,
        }

        raw_rows = cache.get(query, [])

        if not raw_rows:
            results.append({"product": product_out, "matches": []})
            continue

        max_bm25 = max((r["bm25_raw"] for r in raw_rows), default=1.0) or 1.0

        scored = []
        for r in raw_rows:
            bm25 = float(r["bm25_raw"]) / max_bm25
            semantic = _semantic_mock(query, r)
            okpd = _okpd_score(r)
            final = round(0.5 * bm25 + 0.3 * semantic + 0.2 * okpd, 4)

            if final < min_score:
                continue

            pn = r.get("platform_number") or ""
            ln = r.get("lot_number") or ""
            proc_id = f"{pn}_{ln}" if pn else str(r["id"])

            scored.append({
                "procurement_id": proc_id,
                "platform": r.get("platform_brief") or "",
                "publish_date": str(r["publish_date"])[:10] if r.get("publish_date") else None,
                "procedure_name": r.get("procedure_name") or "",
                "lot_subject": r.get("lot_subject") or "",
                "unit_name": r.get("unit_name") or "",
                "okpd_code": r.get("unit_okpd_code") or "",
                "scores": {
                    "okpd": round(okpd, 2),
                    "bm25": round(bm25, 2),
                    "semantic": round(semantic, 2),
                    "final": round(final, 2),
                },
                "relevance": _relevance_label(final),
            })

        scored.sort(key=lambda x: x["scores"]["final"], reverse=True)
        scored = scored[:top_n]

        if scored:
            matched_count += 1
            score_sum += scored[0]["scores"]["final"]

        results.append({"product": product_out, "matches": scored})

    payload = {
        "summary": {
            "total_products": len(products),
            "matched": matched_count,
            "unmatched": len(products) - matched_count,
            "avg_score": round(score_sum / matched_count, 2) if matched_count else 0.0,
            "processing_time_sec": round(time.perf_counter() - start, 2),
        },
        "results": results,
    }

    await _phase("ml_scoring", "Сопоставление номенклатуры с закупками (ML)…")
    payload = await _apply_ml_service(payload)

    await _phase("finalizing", "Формирование отчёта…")
    return payload


async def _apply_ml_service(payload: dict[str, Any]) -> dict[str, Any]:
    """
    If ML_SERVICE_URL is set, POST JSON and expect the same schema back.
    Otherwise short delay (pipeline step visible) and return payload unchanged.
    """
    url = os.getenv("ML_SERVICE_URL", "").strip()
    if not url:
        await asyncio.sleep(0.35)
        return payload

    timeout = float(os.getenv("ML_SERVICE_TIMEOUT_SEC", "120"))
    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.post(
            url,
            content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        r.raise_for_status()
        out = r.json()
        if not isinstance(out, dict) or "results" not in out or "summary" not in out:
            raise ValueError("ML service response must include summary and results")
        return out


# ── In-memory jobs ────────────────────────────────────────────────────────────

_MAX_JOBS = 64


@dataclass
class MatchJob:
    id: str
    status: str = "pending"
    phase: str | None = None
    message: str = ""
    error: str | None = None
    result: dict[str, Any] | None = None
    created_at: float = field(default_factory=time.time)


_jobs: dict[str, MatchJob] = {}
_jobs_lock = asyncio.Lock()


async def _set_job(job_id: str, **kwargs: Any) -> None:
    async with _jobs_lock:
        j = _jobs.get(job_id)
        if not j:
            return
        for k, v in kwargs.items():
            setattr(j, k, v)


async def _run_job_task(
    job_id: str,
    raw: bytes,
    top_n: int,
    min_score: float,
) -> None:
    async def cb(phase: str, message: str) -> None:
        await _set_job(job_id, phase=phase, message=message, status="running")

    try:
        await _set_job(job_id, status="running", phase="parsing", message="Чтение и разбор номенклатуры…")
        result = await run_match_from_csv(raw, top_n=top_n, min_score=min_score, phase_callback=cb)
        await _set_job(job_id, status="completed", phase="done", message="Отчёт готов", result=result, error=None)
    except Exception as e:
        await _set_job(
            job_id,
            status="failed",
            phase="error",
            message="Ошибка",
            error=str(e),
            result=None,
        )


def _prune_jobs() -> None:
    if len(_jobs) <= _MAX_JOBS:
        return
    sorted_ids = sorted(_jobs.keys(), key=lambda x: _jobs[x].created_at)
    for jid in sorted_ids[: len(_jobs) - _MAX_JOBS + 1]:
        del _jobs[jid]


# ── Endpoints: sync match (compat) ────────────────────────────────────────────


@router.post("/match")
async def match(
    file: UploadFile = File(...),
    top_n: int = Form(5),
    min_score: float = Form(0.3),
):
    if not file.filename.endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV files are accepted")

    raw = await file.read()
    try:
        result = await run_match_from_csv(raw, top_n=top_n, min_score=min_score)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return result


# ── Endpoints: async jobs ─────────────────────────────────────────────────────


@router.post("/match/jobs")
async def create_match_job(
    file: UploadFile = File(...),
    top_n: int = Form(5),
    min_score: float = Form(0.3),
):
    if not file.filename.endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV files are accepted")

    raw = await file.read()
    job_id = str(uuid.uuid4())

    async with _jobs_lock:
        _prune_jobs()
        _jobs[job_id] = MatchJob(id=job_id, status="queued", message="В очереди…")

    asyncio.create_task(_run_job_task(job_id, raw, top_n, min_score))
    return {"job_id": job_id}


@router.get("/match/jobs/{job_id}")
async def get_match_job(job_id: str):
    async with _jobs_lock:
        job = _jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    out: dict[str, Any] = {
        "job_id": job.id,
        "status": job.status,
        "phase": job.phase,
        "message": job.message,
        "error": job.error,
    }
    if job.status == "completed" and job.result is not None:
        out["result"] = job.result
    return out


@router.get("/match/jobs/{job_id}/catalog")
async def get_job_catalog(job_id: str):
    async with _jobs_lock:
        job = _jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != "completed" or not job.result:
        raise HTTPException(status_code=409, detail="Report is not ready yet")

    rows = []
    for block in job.result.get("results", []):
        p = block.get("product") or {}
        matches = block.get("matches") or []
        rows.append({
            "product_id": p.get("product_id"),
            "name": p.get("name") or "",
            "category": p.get("category") or "",
            "match_count": len(matches),
        })
    return {"items": rows}


@router.get("/match/jobs/{job_id}/lots")
async def get_job_lots(job_id: str, product_id: str | None = None):
    async with _jobs_lock:
        job = _jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != "completed" or not job.result:
        raise HTTPException(status_code=409, detail="Report is not ready yet")

    flat: list[dict[str, Any]] = []
    for block in job.result.get("results", []):
        p = block.get("product") or {}
        pid = p.get("product_id")
        if product_id is not None and pid != product_id:
            continue
        for m in block.get("matches") or []:
            flat.append({**m, "product": p})

    flat.sort(key=lambda x: x.get("scores", {}).get("final", 0), reverse=True)
    return {"matches": flat, "product_id": product_id}
