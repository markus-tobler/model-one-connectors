from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import keyring
from dotenv import dotenv_values
from keyring.errors import KeyringError

ENDPOINT = "MS_FOUNDRY_DECISION_1_ENDPOINT"
DEPLOYMENT = "MS_FOUNDRY_DECISION_1_DEPLOYMENT"
API_KEY = "MS_FOUNDRY_DECISION_1_API_KEY"
TENANT_ID = "MS_FOUNDRY_DECISION_1_TENANT_ID"

KEYRING_SERVICE = "microsoft-decision-mcp"

SYSTEM_ONE_PATH = "/providers/microsoft/v1/systemone"


class SettingsError(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    url: str
    deployment: str
    api_key: str | None = field(default=None, repr=False)
    tenant_id: str | None = None


def resolve(
    environ: Mapping[str, str], cwd: Path, home: Path, secret_store: Callable[[str], str | None]
) -> Settings:
    """Resolves each variable from the environment, ./.env, ~/.env, then the secret store; first non-empty wins.

    The secret store is only consulted for variables that the earlier sources leave empty. With a tenant ID the
    server signs in with Microsoft Entra, so the API key is neither looked up nor used.
    """
    lookups = [environ.get, dotenv_values(cwd / ".env").get, dotenv_values(home / ".env").get, secret_store]

    def find(name: str) -> str | None:
        return next((v.strip() for lookup in lookups if (v := lookup(name)) and v.strip()), None)

    # The tenant ID is not secret and decides whether the key is needed at all, so the secret store is not asked for it.
    tenant_id = next((v.strip() for lookup in lookups[:-1] if (v := lookup(TENANT_ID)) and v.strip()), None)
    required = (ENDPOINT, DEPLOYMENT) if tenant_id else (ENDPOINT, DEPLOYMENT, API_KEY)
    values = {name: value for name in required if (value := find(name))}

    missing = [name for name in required if name not in values]
    if missing:
        raise SettingsError(
            f"Missing configuration: {', '.join(missing)}. Set each as an environment variable, "
            f"in {cwd / '.env'}, in {home / '.env'}, or in the OS credential store with "
            f"'uvx keyring set {KEYRING_SERVICE} <variable>'. To sign in with the Azure CLI instead of an API key, "
            f"set {TENANT_ID}."
        )

    return Settings(
        url=system_one_url(values[ENDPOINT]),
        deployment=values[DEPLOYMENT],
        api_key=values.get(API_KEY),
        tenant_id=tenant_id,
    )


def read_keyring(name: str) -> str | None:
    """Reads a value from the OS credential store; an unavailable store counts as a missing value."""
    try:
        return keyring.get_password(KEYRING_SERVICE, name)
    except KeyringError as ex:
        print(f"microsoft-decision-mcp: cannot read {name} from the credential store: {ex}", file=sys.stderr)
        return None


def system_one_url(endpoint: str) -> str:
    """Keeps only the scheme, host, and port, so a pasted target URI or project endpoint also works."""
    parts = urlsplit(endpoint)
    if parts.scheme != "https" or not parts.hostname:
        raise SettingsError(f"{ENDPOINT} must be an absolute HTTPS URL.")
    host = parts.netloc.rpartition("@")[2]
    return f"https://{host}{SYSTEM_ONE_PATH}"
