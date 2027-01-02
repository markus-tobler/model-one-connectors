import time

import httpx2
import pytest
from azure.core.credentials import AccessToken
from azure.identity import CredentialUnavailableError
from mcp.client import Client

from microsoft_decision_mcp.auth import COGNITIVE_SCOPE, AuthError, auth_headers
from microsoft_decision_mcp.server import create_server
from microsoft_decision_mcp.settings import Settings

URL = "https://my-resource.services.ai.azure.com/providers/microsoft/v1/systemone"
ENTRA = Settings(url=URL, deployment="triage-decision", tenant_id="my-tenant")


@pytest.fixture
def anyio_backend():
    return "asyncio"


class FakeCredential:
    def __init__(self, lifetime=3600, error=None):
        self.lifetime = lifetime
        self.error = error
        self.scopes = []

    def get_token(self, *scopes, **kwargs):
        self.scopes.append(scopes)
        if self.error:
            raise self.error
        return AccessToken(f"token-{len(self.scopes)}", int(time.time()) + self.lifetime)


@pytest.mark.anyio
async def test_key_is_sent_without_a_tenant_id():
    headers = auth_headers(Settings(url=URL, deployment="d", api_key="k"))

    assert await headers() == {"api-key": "k"}


@pytest.mark.anyio
async def test_token_is_reused_while_it_is_valid():
    credential = FakeCredential()
    headers = auth_headers(ENTRA, credential)

    assert await headers() == {"Authorization": "Bearer token-1"}
    assert await headers() == {"Authorization": "Bearer token-1"}
    assert credential.scopes == [(COGNITIVE_SCOPE,)]


@pytest.mark.anyio
async def test_token_is_renewed_shortly_before_it_expires():
    headers = auth_headers(ENTRA, FakeCredential(lifetime=60))

    await headers()

    assert await headers() == {"Authorization": "Bearer token-2"}


@pytest.mark.anyio
async def test_expired_login_is_tried_again_after_a_new_sign_in():
    credential = FakeCredential(error=CredentialUnavailableError("Please run 'az login'"))
    headers = auth_headers(ENTRA, credential)
    with pytest.raises(AuthError, match="az login --tenant my-tenant"):
        await headers()

    credential.error = None

    assert await headers() == {"Authorization": "Bearer token-2"}


@pytest.mark.anyio
async def test_expired_login_is_a_tool_error_without_a_call():
    sent = []
    transport = httpx2.MockTransport(lambda request: sent.append(request))
    auth = auth_headers(ENTRA, FakeCredential(error=CredentialUnavailableError("expired")))

    async with Client(create_server(ENTRA, transport, auth)) as client:
        result = await client.call_tool("evaluate", {"state": "text", "questions": {"q": {"type": "noul"}}})

    assert result.is_error
    assert "az login --tenant my-tenant" in result.content[0].text
    assert sent == []


@pytest.mark.anyio
async def test_evaluate_sends_the_token_and_no_key():
    sent = []

    def handler(request):
        sent.append(request)
        return httpx2.Response(200, json={"answers": {}})

    auth = auth_headers(ENTRA, FakeCredential())
    async with Client(create_server(ENTRA, httpx2.MockTransport(handler), auth)) as client:
        await client.call_tool("evaluate", {"state": "text", "questions": {"q": {"type": "noul"}}})

    [request] = sent
    assert request.headers["authorization"] == "Bearer token-1"
    assert "api-key" not in request.headers


@pytest.mark.anyio
async def test_only_the_first_line_of_a_long_error_is_reported():
    error = CredentialUnavailableError("ERROR: refused\nTraceback (most recent call last):\n  File")

    with pytest.raises(AuthError) as raised:
        await auth_headers(ENTRA, FakeCredential(error=error))()

    assert str(raised.value).endswith("Details: ERROR: refused")
