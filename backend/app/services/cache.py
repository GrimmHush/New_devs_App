"""Caching layer for revenue summaries.

The cache key must identify every input the cached value depends on. Keying on
property_id alone is a tenant-isolation failure, not just a staleness bug:
property ids are only unique within a tenant, so 'prop-001' belongs to both
Sunset Properties and Ocean Rentals. Whichever tenant missed the cache first
would populate it, and the other would be served that tenant's revenue.
"""

import json
import os
from decimal import Decimal
from typing import Any, Dict, Optional

import redis.asyncio as redis

from app.services.reservations import calculate_total_revenue

CACHE_TTL_SECONDS = 300

# Bump when the shape or semantics of the cached payload change, so that entries
# written by a previous version are never read back.
CACHE_VERSION = "v2"

redis_client = redis.Redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"))


def build_cache_key(property_id: str, tenant_id: str, month: Optional[int], year: Optional[int]) -> str:
    """Build a cache key scoped to the tenant, property and reporting period."""
    if not tenant_id:
        raise ValueError("tenant_id is required to build a revenue cache key")

    period = f"{year:04d}-{month:02d}" if month and year else "all"
    return f"revenue:{CACHE_VERSION}:{tenant_id}:{property_id}:{period}"


async def get_revenue_summary(
    property_id: str,
    tenant_id: str,
    month: Optional[int] = None,
    year: Optional[int] = None,
) -> Dict[str, Any]:
    """Fetch a revenue summary, using the cache when a fresh entry exists."""
    cache_key = build_cache_key(property_id, tenant_id, month, year)

    cached = await redis_client.get(cache_key)
    if cached:
        payload = json.loads(cached)
        # Money is serialized as a string so it survives the round trip exactly.
        payload["total"] = Decimal(payload["total"])
        return payload

    result = await calculate_total_revenue(property_id, tenant_id, month=month, year=year)

    serializable = {**result, "total": str(result["total"])}
    await redis_client.set(cache_key, json.dumps(serializable), ex=CACHE_TTL_SECONDS)

    return result
