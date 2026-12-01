"""/api/universe — symbol master lookup (the gateway's, see universe/search.py).

Read-only: the KR list is held in memory and re-read from the gateway on its
own TTL; a US symbol is looked up in the gateway's US master.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter

from ..universe import search as uni_search

router = APIRouter(prefix="/api/universe", tags=["universe"])


@router.get("/search")
def search(q: str = "", region: Optional[str] = None, limit: int = 20) -> dict:
    items = uni_search.search(q, region=region, limit=limit)
    return {"q": q, "region": region, "n": len(items), "results": items}


@router.get("/stats")
def stats() -> dict:
    """KR list health (count + load time) — the ops check in ops notes §8."""
    return uni_search.stats()
