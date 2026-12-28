"""Configuration behavior tests."""

from __future__ import annotations

from collections.abc import Mapping

import pytest
from pydantic import ValidationError

from marketresearch.config.settings import AppConfig, Settings, load_app_config, load_settings


def test_settings_load_windows_auth_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SQL_SERVER", r".\SQLSERVER2026")
    monkeypatch.setenv("SQL_AUTH", "windows")

    settings = Settings(_env_file=None)

    assert settings.sql_server == r".\SQLSERVER2026"
    assert settings.sql_database == "MarketResearch"
    assert settings.sql_auth == "windows"


def test_settings_require_sql_server() -> None:
    with pytest.raises(ValidationError, match="sql_server"):
        Settings(_env_file=None)


def test_load_settings_gives_clear_missing_server_message() -> None:
    with pytest.raises(ValueError, match="SQL_SERVER is required"):
        load_settings(env_file=None)


def test_sql_auth_requires_user_and_password() -> None:
    with pytest.raises(ValidationError, match="SQL_USER is required"):
        Settings(_env_file=None, sql_server="localhost", sql_auth="sql")


def test_sql_auth_requires_password_when_user_is_present() -> None:
    with pytest.raises(ValidationError, match="SQL_PASSWORD is required"):
        Settings(_env_file=None, sql_server="localhost", sql_auth="sql", sql_user="dbuser")


def test_blank_env_placeholders_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SQL_SERVER", "")
    monkeypatch.setenv("SQL_DATABASE", "")

    with pytest.raises(ValidationError, match="sql_server"):
        Settings(_env_file=None)


def test_settings_validate_mt5_broker_iana_timezone() -> None:
    settings = Settings(
        _env_file=None,
        sql_server="localhost",
        mt5_broker_time_zone="Europe/Helsinki",
    )

    assert settings.mt5_broker_time_zone == "Europe/Helsinki"


def test_settings_reject_invalid_mt5_broker_timezone() -> None:
    with pytest.raises(ValidationError, match="valid IANA timezone"):
        Settings(_env_file=None, sql_server="localhost", mt5_broker_time_zone="Not/AZone")


def test_default_config_hash_is_stable_for_reordered_keys() -> None:
    config = load_app_config()
    reversed_payload: Mapping[str, object] = dict(reversed(list(config.model_dump().items())))
    reordered_config = AppConfig.model_validate(reversed_payload)

    assert config.config_hash == reordered_config.config_hash
    assert len(config.config_hash) == 64


def test_config_rejects_unknown_fields() -> None:
    config_payload = load_app_config().model_dump()
    config_payload["unexpected"] = True

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        AppConfig.model_validate(config_payload)


def test_default_config_has_frozen_baseline_parameters() -> None:
    config = load_app_config()

    assert config.technical.ema_fast_period == 20
    assert config.technical.ema_slow_period == 50
    assert config.technical.donchian_period == 20
    assert config.evaluation.target_atr == 1.5
    assert config.evaluation.stop_atr == 1.0
    assert config.evaluation.max_hold_bars_h1 == 24
    assert config.verification.news_max_age_hours == 168
    assert config.verification.geopolitical_max_age_hours == 720
