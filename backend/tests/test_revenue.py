"""Regression tests for the three revenue dashboard defects.

Each test pins down behaviour that the pre-fix code got wrong:

- tenant isolation: the cache key omitted tenant_id, so two tenants sharing a
  property id were served each other's revenue.
- timezone bucketing: month boundaries were compared in UTC, dropping a Paris
  check-in of 2024-03-01 00:30 local (2024-02-29 23:30Z) out of March.
- money precision: totals were coerced to float and never rounded to cents.

The integration tests run against the seeded compose database. Run them from
inside the backend container:

    docker compose exec backend python -m pytest tests -v
"""

from decimal import Decimal

import pytest

from app.services.cache import build_cache_key, get_revenue_summary, redis_client
from app.services.properties import list_properties
from app.services.reservations import calculate_total_revenue, month_bounds
from app.utils.money import quantize_money

# Seeded fixture data (database/seed.sql).
TENANT_A = "tenant-a"  # Sunset Properties
TENANT_B = "tenant-b"  # Ocean Rentals
SHARED_PROPERTY = "prop-001"  # owned by BOTH tenants, with different bookings


# --------------------------------------------------------------------------
# Tenant isolation
# --------------------------------------------------------------------------


def test_cache_key_distinguishes_tenants_sharing_a_property_id():
    """The original key was 'revenue:{property_id}' - identical for both tenants."""
    key_a = build_cache_key(SHARED_PROPERTY, TENANT_A, 3, 2024)
    key_b = build_cache_key(SHARED_PROPERTY, TENANT_B, 3, 2024)

    assert key_a != key_b
    assert TENANT_A in key_a and TENANT_B in key_b


def test_cache_key_distinguishes_reporting_periods():
    assert build_cache_key(SHARED_PROPERTY, TENANT_A, 3, 2024) != build_cache_key(
        SHARED_PROPERTY, TENANT_A, 2, 2024
    )
    assert build_cache_key(SHARED_PROPERTY, TENANT_A, None, None) != build_cache_key(
        SHARED_PROPERTY, TENANT_A, 3, 2024
    )


def test_cache_key_requires_a_tenant():
    with pytest.raises(ValueError):
        build_cache_key(SHARED_PROPERTY, "", 3, 2024)


@pytest.mark.asyncio
async def test_property_list_exposes_only_the_tenants_own_properties():
    """The UI hardcoded all five properties, leaking the other client's names.

    Both tenants own a 'prop-001', but they are different buildings: Sunset's is
    'Beach House Alpha', Ocean's is 'Mountain Lodge Beta'.
    """
    a = await list_properties(TENANT_A)
    b = await list_properties(TENANT_B)

    assert {p["id"] for p in a} == {"prop-001", "prop-002", "prop-003"}
    assert {p["id"] for p in b} == {"prop-001", "prop-004", "prop-005"}

    name_a = next(p["name"] for p in a if p["id"] == SHARED_PROPERTY)
    name_b = next(p["name"] for p in b if p["id"] == SHARED_PROPERTY)
    assert name_a == "Beach House Alpha"
    assert name_b == "Mountain Lodge Beta"


@pytest.mark.asyncio
async def test_cached_tenant_cannot_leak_into_another_tenant():
    """Warm the cache as tenant A, then read as tenant B on the same property id.

    Pre-fix, B was served A's cached 1000.00 across 3 bookings. B's prop-001
    (Mountain Lodge Beta) actually has no reservations at all.
    """
    for tenant in (TENANT_A, TENANT_B):
        await redis_client.delete(build_cache_key(SHARED_PROPERTY, tenant, 3, 2024))

    warmed_a = await get_revenue_summary(SHARED_PROPERTY, TENANT_A, month=3, year=2024)
    then_b = await get_revenue_summary(SHARED_PROPERTY, TENANT_B, month=3, year=2024)

    assert warmed_a["total"] == Decimal("2250.000")
    assert warmed_a["count"] == 4

    assert then_b["total"] == Decimal("0")
    assert then_b["count"] == 0
    assert then_b["tenant_id"] == TENANT_B


# --------------------------------------------------------------------------
# Timezone-correct month bucketing
# --------------------------------------------------------------------------


def test_month_bounds_are_half_open_and_wrap_the_year():
    start, end = month_bounds(2024, 3)
    assert (start.isoformat(), end.isoformat()) == ("2024-03-01T00:00:00", "2024-04-01T00:00:00")

    start, end = month_bounds(2024, 12)
    assert (start.isoformat(), end.isoformat()) == ("2024-12-01T00:00:00", "2025-01-01T00:00:00")


def test_month_bounds_rejects_an_invalid_month():
    with pytest.raises(ValueError):
        month_bounds(2024, 13)


@pytest.mark.asyncio
async def test_late_night_paris_checkin_counts_in_local_march_not_utc_february():
    """res-tz-1 is stored 2024-02-29 23:30Z = 2024-03-01 00:30 in Europe/Paris.

    It belongs to March. Bucketing by UTC put its 1250.00 in February, which is
    why Sunset Properties saw 1000.00 for March instead of 2250.00.
    """
    march = await calculate_total_revenue(SHARED_PROPERTY, TENANT_A, month=3, year=2024)
    february = await calculate_total_revenue(SHARED_PROPERTY, TENANT_A, month=2, year=2024)

    assert march["total"] == Decimal("2250.000")
    assert march["count"] == 4

    assert february["total"] == Decimal("0")
    assert february["count"] == 0


@pytest.mark.asyncio
async def test_all_time_total_matches_the_sum_of_its_months():
    all_time = await calculate_total_revenue(SHARED_PROPERTY, TENANT_A)
    march = await calculate_total_revenue(SHARED_PROPERTY, TENANT_A, month=3, year=2024)

    assert all_time["total"] == march["total"] == Decimal("2250.000")


@pytest.mark.asyncio
async def test_revenue_is_scoped_to_the_owning_tenant():
    """Even uncached, a tenant must never see another tenant's property revenue."""
    a = await calculate_total_revenue(SHARED_PROPERTY, TENANT_A, month=3, year=2024)
    b = await calculate_total_revenue(SHARED_PROPERTY, TENANT_B, month=3, year=2024)

    assert a["total"] == Decimal("2250.000")
    assert b["total"] == Decimal("0")


# --------------------------------------------------------------------------
# Money precision
# --------------------------------------------------------------------------


def test_quantize_money_rounds_half_up_to_cents():
    assert quantize_money(Decimal("333.333")) == Decimal("333.33")
    assert quantize_money(Decimal("333.335")) == Decimal("333.34")
    assert quantize_money(Decimal("2250.000")) == Decimal("2250.00")


def test_sub_cent_amounts_sum_exactly_as_decimal():
    """The float route drifts; Decimal does not.

    prop-001 carries three sub-cent bookings (333.333 + 333.333 + 333.334) which
    must total exactly 1000.00, not 1000.0000000000001.
    """
    exact = Decimal("333.333") + Decimal("333.333") + Decimal("333.334")
    assert exact == Decimal("1000.000")
    assert quantize_money(exact) == Decimal("1000.00")


@pytest.mark.asyncio
async def test_totals_cross_the_service_boundary_as_decimal_never_float():
    summary = await calculate_total_revenue(SHARED_PROPERTY, TENANT_A, month=3, year=2024)
    assert isinstance(summary["total"], Decimal)
