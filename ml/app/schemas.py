from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class ProductInput(BaseModel):
    id: str | None = None
    product_id: str
    category: str
    name: str
    characteristics: str = ""


class MatchScores(BaseModel):
    okpd: float = 0.0
    bm25: float = 0.0
    semantic: float = 0.0
    final: float = 0.0


class ProcurementMatch(BaseModel):
    procurement_id: str
    platform: str = ""
    publish_date: str | None = None
    procedure_name: str = ""
    lot_subject: str = ""
    unit_name: str = ""
    okpd_code: str = ""
    scores: MatchScores
    relevance: Literal["high", "medium", "low"] = "low"


class ProductResult(BaseModel):
    product: ProductInput
    matches: list[ProcurementMatch]


class MatchSummary(BaseModel):
    total_products: int
    matched: int
    unmatched: int
    avg_score: float
    processing_time_sec: float


class MatchResponse(BaseModel):
    summary: MatchSummary
    results: list[ProductResult]


class StatsResponse(BaseModel):
    total_procurements: int
    date_range: dict[str, str]
    top_okpd_sections: list[dict]
    top_platforms: list[dict]
    index_cached: bool
    index_size: int


class FeedbackRequest(BaseModel):
    product_id: str
    procurement_id: str
    relevant: bool
    comment: str | None = None


class FeedbackResponse(BaseModel):
    status: str
