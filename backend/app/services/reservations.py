"""Revenue aggregation over reservations.

Two invariants this module exists to protect:

1. Every query is scoped by BOTH property_id and tenant_id. `property_id` is only
   unique within a tenant (both tenant-a and tenant-b own a 'prop-001'), so a
   query filtered on property alone will happily return another client's money.
2. A reservation belongs to the calendar month it starts in *at the property's
   own timezone*, not in UTC. A Paris check-in at 2024-03-01 00:30 local is
   stored as 2024-02-29 23:30Z; bucketing that by UTC drops it out of March.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, Optional

from sqlalchemy import text

from app.core.database_pool import db_pool

# Sums are computed in Postgres NUMERIC (exact base-10), never float.
# check_in_date is TIMESTAMPTZ; "AT TIME ZONE p.timezone" renders it as the wall
# clock at the property, which is what the month boundaries are compared against.
_REVENUE_QUERY = """
    SELECT
        COALESCE(SUM(r.total_amount), 0) AS total_revenue,
        COUNT(*)                         AS reservation_count,
        MIN(r.currency)                  AS currency,
        COUNT(DISTINCT r.currency)       AS currency_count
    FROM reservations r
    JOIN properties p
      ON p.id = r.property_id
     AND p.tenant_id = r.tenant_id
    WHERE r.property_id = :property_id
      AND r.tenant_id = :tenant_id
      -- CAST(...) rather than '::timestamp': SQLAlchemy's text() treats ':' as the
      -- start of a bind parameter and misparses the Postgres cast operator.
      AND (
            CAST(:start_date AS timestamp) IS NULL
            OR (r.check_in_date AT TIME ZONE p.timezone) >= CAST(:start_date AS timestamp)
          )
      AND (
            CAST(:end_date AS timestamp) IS NULL
            OR (r.check_in_date AT TIME ZONE p.timezone) < CAST(:end_date AS timestamp)
          )
"""


def month_bounds(year: int, month: int) -> tuple[datetime, datetime]:
    """Return the [start, end) local-time bounds of a calendar month."""
    if not 1 <= month <= 12:
        raise ValueError(f"month must be in 1..12, got {month}")

    start_date = datetime(year, month, 1)
    if month == 12:
        end_date = datetime(year + 1, 1, 1)
    else:
        end_date = datetime(year, month + 1, 1)
    return start_date, end_date


async def calculate_total_revenue(
    property_id: str,
    tenant_id: str,
    month: Optional[int] = None,
    year: Optional[int] = None,
) -> Dict[str, Any]:
    """Aggregate revenue for one property owned by one tenant.

    When `month` and `year` are supplied the window is that calendar month in the
    property's local timezone; otherwise all reservations are included.

    Raises on database failure. Revenue is a financial figure - reporting a
    fabricated number is strictly worse than reporting an error.
    """
    if (month is None) != (year is None):
        raise ValueError("month and year must be provided together")

    if month is not None:
        start_date, end_date = month_bounds(year, month)
    else:
        start_date = end_date = None

    async with db_pool.get_session() as session:
        result = await session.execute(
            text(_REVENUE_QUERY),
            {
                "property_id": property_id,
                "tenant_id": tenant_id,
                "start_date": start_date,
                "end_date": end_date,
            },
        )
        row = result.one()

    if row.currency_count > 1:
        # Summing across currencies would produce a meaningless number.
        raise ValueError(
            f"property {property_id} has reservations in {row.currency_count} currencies; "
            "revenue cannot be aggregated into a single total"
        )

    return {
        "property_id": property_id,
        "tenant_id": tenant_id,
        "total": Decimal(str(row.total_revenue)),
        "currency": row.currency or "USD",
        "count": row.reservation_count,
        "month": month,
        "year": year,
    }


async def calculate_monthly_revenue(property_id: str, tenant_id: str, month: int, year: int) -> Decimal:
    """Revenue for a single calendar month, in the property's local timezone."""
    summary = await calculate_total_revenue(property_id, tenant_id, month=month, year=year)
    return summary["total"]
