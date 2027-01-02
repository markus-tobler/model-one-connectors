"""Authentication against the Foundry resource: an API key, or the Azure CLI login of one tenant."""

import time
from collections.abc import Awaitable, Callable

import anyio.to_thread
from azure.core.credentials import TokenCredential
from azure.core.exceptions import ClientAuthenticationError
from azure.identity import AzureCliCredential, CredentialUnavailableError

from microsoft_decision_mcp.settings import Settings

COGNITIVE_SCOPE = "https://cognitiveservices.azure.com/.default"

# The Azure CLI takes a few seconds to start, and longer on a busy machine.
CLI_TIMEOUT_SECONDS = 30
REFRESH_MARGIN_SECONDS = 300

AuthHeaders = Callable[[], Awaitable[dict[str, str]]]


class AuthError(Exception):
    pass


def _first_line(message: str) -> str:
    """The Azure CLI may answer with a whole traceback, which would only fill the context of the agent."""
    return next((line.strip() for line in message.splitlines() if line.strip()), "none")[:300]


def auth_headers(settings: Settings, credential: TokenCredential | None = None) -> AuthHeaders:
    """Returns a function that builds the headers of one request. A token is reused until shortly before it expires."""
    if settings.tenant_id is None:
        key = settings.api_key or ""

        async def key_headers() -> dict[str, str]:
            return {"api-key": key}

        return key_headers

    tenant = settings.tenant_id
    source = credential or AzureCliCredential(tenant_id=tenant, process_timeout=CLI_TIMEOUT_SECONDS)
    cached = None

    async def token_headers() -> dict[str, str]:
        nonlocal cached
        if cached is None or cached.expires_on - REFRESH_MARGIN_SECONDS <= time.time():
            try:
                cached = await anyio.to_thread.run_sync(source.get_token, COGNITIVE_SCOPE)
            except (ClientAuthenticationError, CredentialUnavailableError) as ex:
                raise AuthError(
                    "Microsoft Entra sign-in failed, the Azure CLI login is missing or has expired. "
                    f"Run 'az login --tenant {tenant}' and try again. Details: {_first_line(ex.message)}"
                ) from ex
        return {"Authorization": f"Bearer {cached.token}"}

    return token_headers
