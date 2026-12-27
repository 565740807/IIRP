import tomllib
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="IIRP_", env_file=ROOT / ".env", extra="ignore")
    database_url: str = Field(repr=False)
    runtime_dir: Path = ROOT / "runtime"
    port: int = 18081
    # More host names the page answers to, comma separated, besides this machine's own
    # (for example the name of an HTTPS proxy on a private VPN that keeps the Host header).
    allowed_hosts: str = ""
    mode: str = "development"
    # A read-only guest process: only routes marked for guests answer (``iirp.access``).
    guest: bool = False
    # The guest database role's password, given to the owner's web process while the guest
    # entry is on; without it the role cannot log in (``iirp.dbroles``).
    guest_db_password: str = Field(default="", repr=False)
    # The key a guest process hashes each guest's VPN login with into the name of their sandbox
    # (``iirp.guest``); a guest process does not start without one of 32 characters or more.
    guest_principal_key: str = Field(default="", repr=False)
    # The owner's own login names on the private VPN, comma separated. With any listed, the
    # owner's page refuses requests whose VPN identity header names another login
    # (``iirp.api.app.OwnerLogins``). Empty: no check.
    owner_logins: str = Field(default="", repr=False)
    sec_user_agent: str = Field(default="", repr=False)
    tiingo_api_key: str = Field(default="", repr=False)
    # Whether a Tiingo token is set, for the web process, which is not given the token itself
    # (deploy/compose.yaml); the worker reads its token (``iirp.market.tiingo.enabled``).
    tiingo_enabled: bool = False
    min_free_bytes: int = 10 * 1024**3
    # Where backups are kept, on another disk than the database and the source files
    # (``iirp.storage.backup_location``). Empty: runtime_dir/backups.
    backup_dir: str = ""
    # Total size the backups may take in backup_dir; retention keeps them within it.
    backup_max_bytes: int = 100 * 1024**3
    # The PostgreSQL server the restore check creates its scratch databases on, apart
    # from the live one (deploy/compose.yaml: the restore-db service). Empty: the
    # database_url server, for development and tests.
    restore_database_url: str = Field(default="", repr=False)
    # A directory on the restore server's disk (its data, mounted read-only) whose free space
    # the restore check's scratch databases take. Empty: the database_url server's disk.
    restore_server_dir: str = ""

    @field_validator("tiingo_enabled", mode="before")
    @classmethod
    def _unset_is_false(cls, value):
        # Compose passes an empty value when no token is set.
        return False if value == "" else value

    @property
    def backups_dir(self) -> Path:
        return Path(self.backup_dir) if self.backup_dir else self.runtime_dir / "backups"


@lru_cache
def settings() -> Settings:
    return Settings()


@lru_cache
def refresh() -> dict:
    """Refresh cadence from config/refresh.toml."""
    with (ROOT / "config/refresh.toml").open("rb") as source:
        return tomllib.load(source)
