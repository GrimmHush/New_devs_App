"""Property lookups, always scoped to the owning tenant."""

from typing import Any, Dict, List

from sqlalchemy import text

from app.core.database_pool import db_pool

_PROPERTIES_QUERY = """
    SELECT id, name, timezone
    FROM properties
    WHERE tenant_id = :tenant_id
    ORDER BY name
"""


async def list_properties(tenant_id: str) -> List[Dict[str, Any]]:
    """Return the properties owned by one tenant."""
    if not tenant_id:
        raise ValueError("tenant_id is required")

    async with db_pool.get_session() as session:
        result = await session.execute(text(_PROPERTIES_QUERY), {"tenant_id": tenant_id})
        rows = result.all()

    return [{"id": row.id, "name": row.name, "timezone": row.timezone} for row in rows]
