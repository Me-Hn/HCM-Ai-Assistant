"""Company-scoped routing configuration and encrypted provider credentials."""

from cryptography.fernet import Fernet, InvalidToken
import psycopg
from psycopg.rows import dict_row

from app.config import get_settings
from app.routing.router import CompanySetting, ModelSetting


class CredentialConfigurationError(RuntimeError):
    pass


def _cipher() -> Fernet:
    secret = get_settings().provider_credentials_key
    if secret is None or not secret.get_secret_value():
        raise CredentialConfigurationError("PROVIDER_CREDENTIALS_KEY is required for company routing")
    try:
        return Fernet(secret.get_secret_value().encode())
    except (ValueError, TypeError) as error:
        raise CredentialConfigurationError("PROVIDER_CREDENTIALS_KEY is invalid") from error


def encrypt_key(key: str) -> bytes:
    return _cipher().encrypt(key.encode())


def decrypt_key(ciphertext: bytes) -> str:
    try:
        return _cipher().decrypt(ciphertext).decode()
    except (InvalidToken, UnicodeDecodeError) as error:
        raise CredentialConfigurationError("Provider credential cannot be decrypted") from error


async def ensure_credentials_ready() -> None:
    async with await psycopg.AsyncConnection.connect(get_settings().database_url) as connection:
        row = await (await connection.execute(
            "SELECT encrypted_api_key FROM provider_connections LIMIT 1"
        )).fetchone()
    if row:
        decrypt_key(row[0])


async def load_company_assignments(company_id: str) -> tuple[dict[str, ModelSetting], CompanySetting] | None:
    """Fetch only the trusted request company's assigned connections."""
    async with await psycopg.AsyncConnection.connect(
        get_settings().database_url, row_factory=dict_row,
    ) as connection:
        rows = await (await connection.execute(
            """SELECT a.tier, a.model_name, a.fallback_max_complexity,
                      c.id AS connection_id, c.provider, c.encrypted_api_key, c.status
               FROM company_model_assignments a
               JOIN provider_connections c ON c.id = a.connection_id
                    AND c.company_id = a.company_id
               WHERE a.company_id = %s""", (company_id,),
        )).fetchall()
        switches = await (await connection.execute(
            "SELECT strong_allowed, auto_fallback, strong_for_personal_data "
            "FROM company_settings WHERE company_id = %s", (company_id,),
        )).fetchone()
        connection_exists = await (await connection.execute(
            "SELECT EXISTS (SELECT 1 FROM provider_connections WHERE company_id = %s) AS present",
            (company_id,),
        )).fetchone()
    if not rows and not connection_exists["present"]:
        return None
    models = {}
    for row in rows:
        if row["status"] == "needs_attention":
            # Keep the assignment visible to the router, which will return a
            # controlled configuration error rather than use another tenant.
            key = None
        else:
            key = decrypt_key(row["encrypted_api_key"])
        models[row["tier"]] = ModelSetting(
            row["connection_id"], row["tier"], row["provider"],
            row["model_name"], None, None, key,
            row["fallback_max_complexity"], True,
        )
    company = CompanySetting(**switches) if switches else CompanySetting()
    return models, company
