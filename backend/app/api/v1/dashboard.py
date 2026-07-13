from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.auth import authenticate_request
from app.models.auth import AuthenticatedUser
from app.services.cache import get_revenue_summary
from app.services.properties import list_properties
from app.utils.money import format_money

router = APIRouter()


def _require_tenant(current_user: AuthenticatedUser) -> str:
    """The tenant comes from the authenticated identity, never from the request."""
    tenant_id = current_user.tenant_id
    if not tenant_id:
        raise HTTPException(status_code=403, detail="No tenant associated with this account")
    return tenant_id


@router.get("/dashboard/properties")
async def get_dashboard_properties(
    current_user: AuthenticatedUser = Depends(authenticate_request),
) -> Dict[str, Any]:
    """The properties this tenant owns.

    The UI previously hardcoded all five seeded properties, which showed every
    client the other client's property names (Ocean Rentals saw prop-001 labelled
    'Beach House Alpha', Sunset's name for it) and offered properties they do not own.
    """
    tenant_id = _require_tenant(current_user)
    return {"properties": await list_properties(tenant_id)}


@router.get("/dashboard/summary")
async def get_dashboard_summary(
    property_id: str,
    month: Optional[int] = Query(None, ge=1, le=12),
    year: Optional[int] = Query(None, ge=2000, le=2100),
    current_user: AuthenticatedUser = Depends(authenticate_request),
) -> Dict[str, Any]:
    """Revenue summary for one property, scoped to the caller's tenant.

    `month`/`year` select a reporting period in the property's local timezone;
    omit both for an all-time total.
    """
    if (month is None) != (year is None):
        raise HTTPException(status_code=400, detail="month and year must be provided together")

    tenant_id = _require_tenant(current_user)

    revenue_data = await get_revenue_summary(property_id, tenant_id, month=month, year=year)

    return {
        "property_id": revenue_data["property_id"],
        # Serialized as a decimal string: a JSON number is an IEEE-754 double and
        # would reintroduce the sub-cent drift on the client.
        "total_revenue": format_money(revenue_data["total"]),
        "currency": revenue_data["currency"],
        "reservations_count": revenue_data["count"],
        "period": {"month": month, "year": year},
    }
