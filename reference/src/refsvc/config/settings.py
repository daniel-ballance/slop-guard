"""Typed environment settings."""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded exclusively from environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="REFSVC_",
        extra="forbid",
        frozen=True,
    )

    service_name: str = "refsvc"
    database_url: str = "sqlite+aiosqlite:///:memory:"
    tax_service_url: str = "http://localhost:9001"
    http_timeout_seconds: float = Field(default=5.0, gt=0.0)
    otlp_endpoint: str | None = None
    default_tax_bps: int = Field(default=800, ge=0, le=10_000)
