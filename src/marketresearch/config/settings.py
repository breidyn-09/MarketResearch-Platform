"""Environment settings and versioned application configuration."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Secrets and machine-specific connection settings loaded from environment or `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        case_sensitive=False,
    )

    sql_server: str
    sql_database: str = "MarketResearch"
    sql_auth: Literal["windows", "sql"] = "windows"
    sql_user: str | None = None
    sql_password: SecretStr | None = None
    fred_api_key: SecretStr | None = None
    bls_api_key: SecretStr | None = None
    mt5_path: str | None = None
    mt5_broker_time_zone: str | None = None
    llm_backend: str = "ollama"
    ollama_model: str | None = None

    @field_validator("sql_server", "sql_database")
    @classmethod
    def reject_blank_values(cls, value: str) -> str:
        """Reject blank connection fields while allowing empty `.env.example` placeholders."""
        if not value.strip():
            raise ValueError("must not be blank")
        return value.strip()

    @field_validator("mt5_broker_time_zone")
    @classmethod
    def validate_mt5_time_zone(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        zone_name = value.strip()
        try:
            ZoneInfo(zone_name)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("MT5_BROKER_TIME_ZONE must be a valid IANA timezone") from exc
        return zone_name

    @model_validator(mode="after")
    def require_sql_credentials_for_sql_auth(self) -> Settings:
        """Require a username and password when SQL authentication is selected."""
        if self.sql_auth == "sql":
            if not self.sql_user or not self.sql_user.strip():
                raise ValueError("SQL_USER is required when SQL_AUTH=sql")
            if self.sql_password is None or not self.sql_password.get_secret_value().strip():
                raise ValueError("SQL_PASSWORD is required when SQL_AUTH=sql")
        return self


class StrictConfigModel(BaseModel):
    """Base for versioned config files that reject unknown keys."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class TechnicalConfig(StrictConfigModel):
    ema_fast_period: int = Field(default=20, gt=0)
    ema_slow_period: int = Field(default=50, gt=0)
    donchian_period: int = Field(default=20, gt=0)
    rsi_period: int = Field(default=14, gt=0)
    atr_period: int = Field(default=14, gt=0)
    atr_percentile_window: int = Field(default=100, gt=0)
    efficiency_ratio_period: int = Field(default=20, gt=0)
    momentum_period: int = Field(default=12, gt=0)
    fractal_radius: int = Field(default=2, ge=1, le=10)
    lookback_bars: int = Field(default=500, gt=0, le=5_000)

    @model_validator(mode="after")
    def check_period_order(self) -> TechnicalConfig:
        if self.ema_fast_period >= self.ema_slow_period:
            raise ValueError("ema_fast_period must be less than ema_slow_period")
        return self


class StatisticalConfig(StrictConfigModel):
    neighbors: int = Field(default=50, gt=0)
    minimum_effective_n: int = Field(default=30, gt=0)
    horizon_minutes: int = Field(default=60, gt=0)
    bootstrap_samples: int = Field(default=1_000, ge=100, le=20_000)
    random_seed: int = Field(default=42, ge=0)

    @model_validator(mode="after")
    def check_sample_threshold(self) -> StatisticalConfig:
        if self.minimum_effective_n > self.neighbors:
            raise ValueError("minimum_effective_n must not exceed neighbors")
        return self


class EvaluationConfig(StrictConfigModel):
    target_atr: float = Field(gt=0)
    stop_atr: float = Field(gt=0)
    max_hold_bars_h1: int = Field(gt=0)
    assumed_slippage_pips: float | None = Field(default=None, ge=0)


class DecisionConfig(StrictConfigModel):
    confidence_threshold: float | None = Field(default=None, ge=0, le=1)
    signal_reliability_threshold: float | None = Field(default=None, ge=0, le=1)
    minimum_action_oos_sample: int = Field(default=30, gt=0)


class VerificationConfig(StrictConfigModel):
    """Versioned validity windows used to label old event reports as outdated."""

    news_max_age_hours: int = Field(default=168, gt=0, le=8_760)
    geopolitical_max_age_hours: int = Field(default=720, gt=0, le=8_760)


class IntegrationConfig(StrictConfigModel):
    """Versioned state precedence and critical-contradiction thresholds."""

    high_importance_threshold: float = Field(default=0.75, ge=0, le=1)
    high_confidence_threshold: float = Field(default=0.75, ge=0, le=1)
    signal_reliability_threshold: float = Field(default=0.55, ge=0, le=1)
    statistical_directional_threshold: float = Field(default=0.55, gt=0.5, le=1)
    minimum_statistical_effective_n: int = Field(default=30, gt=0)


class AppConfig(StrictConfigModel):
    """Structured, hashable configuration for research behavior."""

    schema_version: str
    technical: TechnicalConfig
    statistical: StatisticalConfig
    evaluation: EvaluationConfig
    decision: DecisionConfig
    verification: VerificationConfig
    integration: IntegrationConfig

    @property
    def canonical_json(self) -> str:
        """Return canonical JSON suitable for persistence and stable hashing."""
        return json.dumps(
            self.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )

    @property
    def config_hash(self) -> str:
        """Return the SHA-256 hash of the canonical configuration JSON."""
        return hashlib.sha256(self.canonical_json.encode("utf-8")).hexdigest()


def load_app_config(path: Path | None = None) -> AppConfig:
    """Load and validate YAML config, defaulting to the packaged `default.yaml`."""
    config_path = path or Path(__file__).with_name("default.yaml")
    try:
        raw_config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"Could not read configuration file: {config_path}") from exc
    if not isinstance(raw_config, dict):
        raise ValueError(f"Configuration file must contain a YAML mapping: {config_path}")
    return AppConfig.model_validate(raw_config)


def load_settings(*, env_file: str | Path | None = ".env") -> Settings:
    """Load environment settings and explain the required SQL setting on failure."""
    try:
        # BaseSettings accepts `_env_file` at runtime although mypy omits the dynamic keyword.
        return Settings(_env_file=env_file)  # type: ignore[call-arg]
    except ValidationError as exc:
        if "sql_server" in str(exc):
            raise ValueError("SQL_SERVER is required; set it in the environment or .env") from exc
        raise
