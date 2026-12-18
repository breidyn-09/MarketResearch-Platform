"""Connection helper tests using explicitly synthetic test doubles."""

from __future__ import annotations

from typing import Any

import pyodbc
import pytest

from marketresearch.config.settings import Settings
from marketresearch.db.connection import (
    DatabaseConfigurationError,
    DatabaseConnectionError,
    build_connection_string,
    choose_odbc_driver,
    open_connection,
    transaction,
)

FAKE_ODBC_DRIVERS = ["ODBC Driver 17 for SQL Server", "ODBC Driver 18 for SQL Server"]


class FakeConnection:
    """Synthetic connection that records transaction outcomes for unit tests."""

    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.closes = 0

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        self.closes += 1


def fake_settings(**overrides: Any) -> Settings:
    """Return clearly synthetic settings for unit tests only."""
    payload: dict[str, Any] = {
        "sql_server": r"test-host\TESTINSTANCE",
        "sql_database": "SyntheticDatabase",
        "sql_auth": "windows",
    }
    payload.update(overrides)
    return Settings(_env_file=None, **payload)


def test_driver_selection_prefers_driver_18_from_fake_list() -> None:
    assert choose_odbc_driver(FAKE_ODBC_DRIVERS) == "ODBC Driver 18 for SQL Server"


def test_driver_selection_rejects_missing_driver() -> None:
    with pytest.raises(DatabaseConfigurationError, match="Driver 18 or 17"):
        choose_odbc_driver(["SQL Server"])


def test_windows_auth_connection_string_has_no_sql_credentials() -> None:
    connection_string = build_connection_string(
        fake_settings(),
        installed_drivers=FAKE_ODBC_DRIVERS,
    )

    assert "SERVER={test-host\\TESTINSTANCE}" in connection_string
    assert "Trusted_Connection=yes" in connection_string
    assert "UID=" not in connection_string
    assert "PWD=" not in connection_string


def test_connection_string_can_target_master_for_database_creation() -> None:
    connection_string = build_connection_string(
        fake_settings(),
        installed_drivers=FAKE_ODBC_DRIVERS,
        database="master",
    )

    assert "DATABASE={master}" in connection_string


def test_sql_auth_connection_string_uses_synthetic_credentials() -> None:
    settings = fake_settings(
        sql_auth="sql",
        sql_user="synthetic-user",
        sql_password="unit-test-only-secret",
    )

    connection_string = build_connection_string(settings, installed_drivers=FAKE_ODBC_DRIVERS)

    assert "UID={synthetic-user}" in connection_string
    assert "PWD={unit-test-only-secret}" in connection_string


def test_open_connection_hides_synthetic_driver_error() -> None:
    synthetic_secret = "unit-test-only-secret"

    def fake_connect(*_: Any, **__: Any) -> pyodbc.Connection:
        raise pyodbc.Error(f"synthetic driver detail {synthetic_secret}")

    with pytest.raises(DatabaseConnectionError) as error:
        open_connection(
            fake_settings(),
            installed_drivers=FAKE_ODBC_DRIVERS,
            connect_fn=fake_connect,
        )

    assert synthetic_secret not in str(error.value)
    assert isinstance(error.value.__cause__, pyodbc.Error)


def test_open_connection_passes_autocommit_setting() -> None:
    connect_options: dict[str, Any] = {}

    def fake_connect(*_: Any, **kwargs: Any) -> pyodbc.Connection:
        connect_options.update(kwargs)
        return FakeConnection()  # type: ignore[return-value]

    connection = open_connection(
        fake_settings(),
        installed_drivers=FAKE_ODBC_DRIVERS,
        connect_fn=fake_connect,
        database="master",
        autocommit=True,
    )
    connection.close()

    assert connect_options["autocommit"] is True


def test_transaction_commits_and_closes_on_success() -> None:
    fake_connection = FakeConnection()

    def fake_connect(*_: Any, **__: Any) -> pyodbc.Connection:
        return fake_connection  # type: ignore[return-value]

    with transaction(
        fake_settings(),
        installed_drivers=FAKE_ODBC_DRIVERS,
        connect_fn=fake_connect,
    ):
        pass

    assert fake_connection.commits == 1
    assert fake_connection.rollbacks == 0
    assert fake_connection.closes == 1


def test_transaction_rolls_back_and_closes_on_synthetic_failure() -> None:
    fake_connection = FakeConnection()

    def fake_connect(*_: Any, **__: Any) -> pyodbc.Connection:
        return fake_connection  # type: ignore[return-value]

    with pytest.raises(RuntimeError, match="synthetic transaction failure"):
        with transaction(
            fake_settings(),
            installed_drivers=FAKE_ODBC_DRIVERS,
            connect_fn=fake_connect,
        ):
            raise RuntimeError("synthetic transaction failure")

    assert fake_connection.commits == 0
    assert fake_connection.rollbacks == 1
    assert fake_connection.closes == 1
