"""Application settings.

Settings come from three places, in increasing order of precedence: the defaults
declared on :class:`Settings`, a ``config.py`` module (see ``config.example.py``),
and ``ALTERO_``-prefixed environment variables.
"""

import importlib.util
import os
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

#: Prefix for environment variables that override settings.
ENV_PREFIX = "ALTERO_"

#: Environment variable holding an alternative path to the configuration module.
CONFIG_PATH_ENV_VAR = f"{ENV_PREFIX}CONFIG"

#: Default location of the configuration module, relative to the repository root.
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config.py"


class Settings(BaseSettings):
    """Typed application configuration."""

    model_config = SettingsConfigDict(env_prefix=ENV_PREFIX, extra="forbid", frozen=True)

    database_url: str = Field(
        default="sqlite+aiosqlite:///altero.sqlite",
        description="SQLAlchemy database URL. Must use an async driver.",
    )
    database_pool_size: int = Field(
        default=5,
        ge=1,
        description="Database connections kept open for requests to share.",
    )
    database_max_overflow: int = Field(
        default=10,
        ge=0,
        description="Further connections opened beyond the pool when it is exhausted.",
    )
    host: str = Field(default="127.0.0.1", description="Interface the server binds to.")
    port: int = Field(default=8000, ge=1, le=65535, description="Port the server binds to.")
    debug: bool = Field(default=False, description="Enable debug behaviour and SQL echoing.")
    storage_path: Path = Field(
        default=Path("./storage"),
        description="Directory holding attachment files.",
    )
    max_upload_mb: int = Field(
        default=1024,
        ge=1,
        description=(
            "Largest attachment file accepted, in mebibytes, so that a stray "
            "request cannot fill the disk. Every upload is held to it: a "
            "syncing client's and the browser's."
        ),
    )
    restore_document_mb: int = Field(
        default=256,
        ge=1,
        description=(
            "Largest JSON document, uncompressed and in mebibytes, that an "
            "archive restored from the browser may hold. An item takes about "
            "2.5 KB of one, so the default holds a library of 100,000 items. "
            "Each document is parsed whole, at several times its size in "
            "memory; the command line has no limit."
        ),
    )
    restore_documents_mb: int = Field(
        default=384,
        ge=1,
        description=(
            "The most, in mebibytes, that all of a browser restore's JSON "
            "documents may hold together, as all of them are in memory at once."
        ),
    )

    sso_only: bool = Field(
        default=False,
        description=(
            "Use only configured OIDC/SAML providers for browser authentication. "
            "Disables local registration, passwords, recovery, email changes and "
            "local MFA. Sensitive actions require recent SSO reauthentication. "
            "API keys and OAuth tokens remain available for sync. Requires public_url."
        ),
    )

    open_registration: bool = Field(
        default=False,
        description=(
            "Whether anybody may register an account from the browser. Off by "
            "default: an instance is somebody's own server rather than a "
            "service, and an open form on one reachable from the internet is "
            "an invitation to strangers. The very first account is always "
            "allowed regardless, so a fresh container is reachable without "
            "shell access, and so is anyone holding an unanswered invitation "
            "to a group -- which is what makes inviting an address that has no "
            "account here work at all."
        ),
    )

    registration_approval: bool = Field(default=False)
    registration_domains: list[str] = Field(default_factory=list)
    registration_max_pending: int = Field(default=1000, ge=1, le=100000)
    registration_ip_limit: int = Field(default=5, ge=1, le=1000)
    registration_global_limit: int = Field(default=100, ge=1, le=10000)

    password_reset: bool = Field(
        default=False,
        description=(
            "Whether somebody who has forgotten their password may ask for a "
            "link to set a new one. Off by default, because it makes the mail "
            "relay part of the authentication: whoever can read the mailbox "
            "can take the account. An instance whose people are all reachable "
            "by its administrator does not need it, and an administrator "
            "issues a link from the Accounts screen either way. It does "
            "nothing without ALTERO_PUBLIC_URL and ALTERO_SMTP_URL -- a "
            "self-service link written to the log is one anybody who can "
            "read the log can follow -- and "
            "nothing for an account whose address was never confirmed."
        ),
    )

    password_min_length: int = Field(default=8, ge=8, le=1024)
    password_block_common: bool = Field(default=True)

    smtp_url: str = Field(
        default="",
        description=(
            "Relay for outgoing mail, as smtp://[user:password@]host[:port] or "
            "smtps://... smtp:// requires STARTTLS unless the relay is on this "
            "host or the URL ends in ?tls=none. Empty, the default, writes messages to the log "
            "instead, which keeps a fresh instance self-serviceable."
        ),
    )
    mail_from: str = Field(
        default="altero@localhost",
        description="From address on outgoing mail.",
    )
    public_url: str = Field(
        default="",
        description=(
            "Absolute external base URL for API object links, file transfers "
            "and email links. Empty falls back to the request's address for "
            "API links only; account links use relative paths without SMTP. "
            "Required for SMTP, single sign-on, passkeys and the "
            "authorization server, whose identities must not be guessed."
        ),
    )

    forwarded_allow_ips: str = Field(
        default="",
        description=(
            "Addresses of proxies whose X-Forwarded-For and X-Forwarded-Proto "
            "may be believed, comma separated, or '*' to believe any peer. "
            "Empty, the default, trusts nothing and reports the address the "
            "connection actually came from. Behind a TLS terminator that is "
            "the terminator, so both the rate limiter and the record of where "
            "a key was last used see one address for everybody until this is "
            "set. Only ever name a proxy that strips the header it forwards; "
            "anything else lets a caller choose the address attributed to it."
        ),
    )

    rate_limit: int = Field(
        default=0,
        ge=0,
        description=(
            "Requests allowed per API key (or per address, unauthenticated) in "
            "each window. Zero disables the limit, which is the default: a "
            "personal instance has nothing to throttle."
        ),
    )
    rate_limit_window: int = Field(
        default=60,
        gt=0,
        description="Length of the rate-limit window, in seconds.",
    )

    streaming_max_connections: int = Field(
        default=1000,
        ge=0,
        description=(
            "Streaming connections the server holds open at once. One more is "
            "closed with 4429, which the Zotero client answers by retrying "
            "later. Zero disables the limit."
        ),
    )
    streaming_max_connections_per_address: int = Field(
        default=0,
        ge=0,
        description=(
            "Streaming connections one client address may hold open at once, "
            "counted by the address the rate limiter uses. Zero, the default, "
            "disables the limit: behind a proxy not named in forwarded_allow_ips "
            "every client has the proxy's address, as has every client behind "
            "one NAT, and a Zotero client refused here only retries, silently "
            "without live updates. A Zotero client opens one."
        ),
    )

    trash_retention_days: int = Field(
        default=0,
        ge=0,
        description=(
            "How long an item stays in the trash before the server deletes it "
            "for good. Zero, the default, is never: an instance that started "
            "deleting somebody's trash because it was upgraded would be a "
            "surprise of the worst kind. zotero.org empties the trash after 30 "
            "days, and that is the number to set to match it. An administrator "
            "can change this in the browser, where it is stored and takes "
            "precedence over this."
        ),
    )
    activity_retention_days: int = Field(
        default=0,
        ge=0,
        description=(
            "How long delivered group activity is kept. It is what the "
            "notifications were sent from and what an activity log would be "
            "built out of, and it grows without bound. Zero is never."
        ),
    )
    upload_retention_hours: int = Field(
        default=24,
        ge=0,
        description=(
            "How long an authorized file upload whose bytes never arrived is "
            "remembered. Nothing is lost by forgetting one: the client asks "
            "again. Zero is never."
        ),
    )
    retention_interval: int = Field(
        default=0,
        ge=0,
        description=(
            "How often, in seconds, to apply the retention periods above. "
            "Zero, the default, means the server never does it on its own and "
            "`altero retention run` is the only thing that does -- which is "
            "the right shape for an instance whose operator would rather "
            "deletion happened when they asked for it. 3600 is a sensible "
            "number for one that should not need asking."
        ),
    )

    group_digest_quiet_period: int = Field(
        default=900,
        ge=0,
        description=(
            "How long a group library must be quiet, in seconds, before what "
            "happened in it is sent to the members who asked. A client syncs "
            "in batches, so this is what turns one sync into one message "
            "rather than ten. Members are subscribed to nothing by default, "
            "so this changes nothing until somebody opts in."
        ),
    )
    group_digest_interval: int = Field(
        default=60,
        ge=0,
        description=(
            "How often, in seconds, to look for group activity that has "
            "settled. Zero turns group notifications off outright: nothing is "
            "sent and nothing is shown, though activity is still recorded."
        ),
    )

    @property
    def max_upload_bytes(self) -> int:
        """:attr:`max_upload_mb` in the unit an upload is counted in."""
        return self.max_upload_mb * 1024 * 1024


def _read_config_module(path: Path) -> dict[str, Any]:
    """Return the settings defined by the config module at ``path``.

    Only uppercase module-level names are considered, so imports and helper
    variables inside the config file are ignored. A missing file yields an empty
    mapping, letting a fresh checkout run on the defaults alone.
    """
    if not path.is_file():
        return {}

    spec = importlib.util.spec_from_file_location("altero._config", path)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise ValueError(f"Could not load configuration from {path}")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    known = Settings.model_fields
    values: dict[str, Any] = {}
    for name, value in vars(module).items():
        if not name.isupper() or not name[0].isalpha():
            continue
        field = name.lower()
        if field not in known:
            raise ValueError(f"Unknown setting {name} in {path}")
        values[field] = value
    return values


def _read_environment(environ: Mapping[str, str]) -> dict[str, Any]:
    """Return the settings supplied as ``ALTERO_``-prefixed environment variables.

    Unknown prefixed names are ignored rather than rejected: the environment is a
    shared namespace, and ``ALTERO_CONFIG`` legitimately lives there.
    """
    known = Settings.model_fields
    return {
        field: value
        for name, value in environ.items()
        if name.startswith(ENV_PREFIX) and (field := name[len(ENV_PREFIX) :].lower()) in known
    }


def load_settings(
    config_path: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Settings:
    """Build a :class:`Settings` instance from the config module and the environment.

    ``config_path`` and ``environ`` are injectable so that tests never depend on
    the developer's own ``config.py`` or shell environment.
    """
    environ = os.environ if environ is None else environ

    if config_path is None:
        configured = environ.get(CONFIG_PATH_ENV_VAR)
        config_path = Path(configured) if configured else DEFAULT_CONFIG_PATH

    # Merge order gives the environment the final say; pydantic coerces the
    # resulting strings to the declared field types.
    values = _read_config_module(config_path) | _read_environment(environ)
    return Settings(**values)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, loading them on first use."""
    return load_settings()
