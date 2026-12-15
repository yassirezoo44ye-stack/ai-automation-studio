"""Custom agents saved in AI Workspace are visible in AgentOS."""
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

import pytest

from app.routers.agent_os_api import agentos_agents


@pytest.mark.asyncio
async def test_agentos_lists_only_the_authenticated_users_saved_agents():
    user_id = uuid.uuid4()
    custom_id = uuid.uuid4()
    conn = MagicMock()
    conn.fetch = AsyncMock(return_value=[{
        "id": custom_id,
        "name": "لوفي - ون بيس",
        "avatar": "luffy",
        "description": "قائد قبعة القش",
    }])
    acquire = MagicMock()
    acquire.__aenter__ = AsyncMock(return_value=conn)
    acquire.__aexit__ = AsyncMock(return_value=False)
    pool = MagicMock()
    pool.acquire.return_value = acquire

    kernel = MagicMock()
    kernel.visible_agents.return_value = []
    request = MagicMock()

    with patch("app.agents.kernel.get_agent_kernel", return_value=kernel), \
         patch("app.agents.memory.get_memory"), \
         patch("app.agents.liveness.snapshot", return_value={}), \
         patch("app.tenancy.context.optional_org_id", AsyncMock(return_value=None)), \
         patch("app.tenancy.context.optional_user_id", AsyncMock(return_value=str(user_id))), \
         patch("app.core.db.ensure_agents_table", AsyncMock()), \
         patch("app.core.db.get_pool", return_value=pool):
        result = await agentos_agents(request)

    assert result["count"] == 1
    saved = result["agents"][0]
    assert saved["id"] == f"custom:{custom_id}"
    assert saved["name"] == "لوفي - ون بيس"
    assert saved["group"] == "Custom"
    assert saved["live"] == {"status": "idle"}
    assert conn.fetch.call_args.args[1] == str(user_id)
    assert "WHERE user_id=$1" in conn.fetch.call_args.args[0]
