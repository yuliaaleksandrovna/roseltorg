from datetime import datetime, timezone

from fastapi import APIRouter

from ..database import get_connection

router = APIRouter()


@router.get("/stats")
async def stats():
    conn = await get_connection()
    try:
        total = await conn.fetchval("SELECT COUNT(*) FROM procurement")

        platform_rows = await conn.fetch(
            "SELECT platform_brief, COUNT(*) AS cnt FROM procurement "
            "GROUP BY platform_brief ORDER BY cnt DESC"
        )
        platforms = {
            (r["platform_brief"] or "unknown"): r["cnt"]
            for r in platform_rows
        }

        okpd_count = await conn.fetchval(
            "SELECT COUNT(*) FROM procurement "
            "WHERE unit_okpd_code IS NOT NULL AND unit_okpd_code <> ''"
        )

        return {
            "total_procurements": total,
            "platforms": platforms,
            "okpd_coverage_pct": round(okpd_count / total * 100, 1) if total else 0.0,
            "indexed_at": datetime.now(timezone.utc).isoformat(),
        }
    finally:
        await conn.close()
