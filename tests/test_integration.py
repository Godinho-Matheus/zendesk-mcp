import os

import pytest

from zendesk_mcp.api import ZendeskAPI
from zendesk_mcp.config import Settings
from zendesk_mcp.transport import Transport


@pytest.mark.integration
async def test_live_oauth_and_groups() -> None:
    if os.getenv("ZENDESK_RUN_INTEGRATION") != "1":
        pytest.skip("Integração real exige ZENDESK_RUN_INTEGRATION=1.")
    transport = Transport(Settings.load())
    try:
        assert await ZendeskAPI(transport).health() == {
            "status": "ok", "check": "oauth_and_groups_read",
        }
    finally:
        await transport.close()
