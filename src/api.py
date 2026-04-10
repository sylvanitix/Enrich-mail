"""
API REST FastAPI — Enrichissement email.

Endpoints :
  POST /enrich          → enrichit un contact
  POST /enrich/batch    → enrichit une liste (max 100)
  GET  /health          → health check
  GET  /stats           → statistiques de session
"""
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from loguru import logger
import sys

from .enricher import enrich, enrich_batch
from .models import EnrichRequest, EnrichResult

# Logging structuré
logger.remove()
logger.add(sys.stdout, format="{time:YYYY-MM-DD HH:mm:ss} | {level} | {message}", level="INFO")

# Stats en mémoire (reset au redémarrage)
_stats: dict = defaultdict(int)
_start_time = time.time()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Email Enricher API starting up")
    yield
    logger.info("Email Enricher API shutting down")


app = FastAPI(
    title="Email Enricher",
    description="Système d'enrichissement email 100% gratuit — Pattern + SMTP + Scraping",
    version="1.0.0",
    lifespan=lifespan,
)


# ---------------------------------------------------------------------------
# Schemas API
# ---------------------------------------------------------------------------

class EnrichRequestAPI(BaseModel):
    first_name: str = Field(..., example="Jean")
    last_name: str = Field(..., example="Dupont")
    domain: Optional[str] = Field(None, example="acme.fr")
    company: Optional[str] = Field(None, example="Acme Corp")

    def to_internal(self) -> EnrichRequest:
        return EnrichRequest(
            first_name=self.first_name,
            last_name=self.last_name,
            domain=self.domain,
            company=self.company,
        )


class EnrichResponseAPI(BaseModel):
    email: Optional[str]
    found: bool
    confidence: float
    source: Optional[str]
    smtp_status: str
    pattern: Optional[str]
    mail_provider: Optional[str]
    domain_is_catch_all: bool
    error: Optional[str]
    candidates: list[dict] = []


class BatchRequestAPI(BaseModel):
    contacts: list[EnrichRequestAPI] = Field(..., max_length=100)
    concurrency: int = Field(default=5, ge=1, le=20)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/health")
async def health():
    return {"status": "ok", "uptime_seconds": round(time.time() - _start_time)}


@app.get("/stats")
async def stats():
    total = _stats["total"]
    found = _stats["found"]
    return {
        "total_enriched": total,
        "found": found,
        "not_found": total - found,
        "match_rate": round(found / total * 100, 1) if total > 0 else 0,
        "by_source": {
            "pattern_smtp": _stats["source_pattern_smtp"],
            "scrape_website": _stats["source_scrape_website"],
            "scrape_search": _stats["source_scrape_search"],
            "pattern_only": _stats["source_pattern_only"],
        },
        "uptime_seconds": round(time.time() - _start_time),
    }


@app.post("/enrich", response_model=EnrichResponseAPI)
async def enrich_one(req: EnrichRequestAPI):
    internal_req = req.to_internal()
    result: EnrichResult = await enrich(internal_req)

    _update_stats(result)

    return _to_api_response(result)


@app.post("/enrich/batch", response_model=list[EnrichResponseAPI])
async def enrich_many(req: BatchRequestAPI):
    if not req.contacts:
        raise HTTPException(status_code=400, detail="contacts list is empty")

    internal_reqs = [c.to_internal() for c in req.contacts]
    results = await enrich_batch(internal_reqs, concurrency=req.concurrency)

    for r in results:
        _update_stats(r)

    return [_to_api_response(r) for r in results]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _to_api_response(result: EnrichResult) -> EnrichResponseAPI:
    return EnrichResponseAPI(
        email=result.email,
        found=result.found,
        confidence=result.confidence,
        source=result.source.value if result.source else None,
        smtp_status=result.smtp_status.value,
        pattern=result.pattern,
        mail_provider=result.mail_provider,
        domain_is_catch_all=result.domain_is_catch_all,
        error=result.error,
        candidates=[
            {
                "email": c.email,
                "pattern": c.pattern,
                "smtp_status": c.smtp_status.value,
                "confidence": c.confidence,
            }
            for c in result.all_candidates
        ],
    )


def _update_stats(result: EnrichResult):
    _stats["total"] += 1
    if result.found:
        _stats["found"] += 1
    if result.source:
        _stats[f"source_{result.source.value}"] += 1
