"""SQL Server connection and transaction helpers."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager

import pyodbc

from marketresearch.config.settings import Settings

ODBC_DRIVER_PREFERENCE = (
    "ODBC Driver 18 for SQL Server",
    "ODBC Driver 17 for SQL Server",
)
CONNECTION_TIMEOUT_SECONDS = 5


class DatabaseConfigurationError(RuntimeError):
    """Raised when the local SQL Server connection cannot be configured."""


class DatabaseConnectionError(RuntimeError):
    """Raised when ODBC cannot open a SQL Server connection."""


def _brace_value(value: str) -> str:
    """Quote a value according to ODBC connection-string brace escaping."""
    return "{" + value.replace("}", "}}") + "}"


def choose_odbc_driver(installed_drivers: Sequence[str] | None = None) -> str:
    """Choose the newest supported installed Microsoft SQL Server ODBC driver."""
    available = (
        tuple(installed_drivers)
        if installed_drivers is not None
        else tuple(pyodbc.drivers())
    )
    for driver in ODBC_DRIVER_PREFERENCE:
        if driver in available:
            return driver
    raise DatabaseConfigurationError(
        "Microsoft ODBC Driver 18 or 17 for SQL Server is required; install one and retry."
    )


def build_connection_string(
    settings: Settings,
    *,
    installed_drivers: Sequence[str] | None = None,
    database: str | None = None,
) -> str:
    """Build an ODBC string without logging or returning credential values separately."""
    driver = choose_odbc_driver(installed_drivers)
    database_name = database or settings.sql_database
    parts = [
        f"DRIVER={_brace_value(driver)}",
        f"SERVER={_brace_value(settings.sql_server)}",
        f"DATABASE={_brace_value(database_name)}",
        "Encrypt=yes",
        "TrustServerCertificate=yes",
    ]
    if settings.sql_auth == "windows":
        parts.append("Trusted_Connection=yes")
    else:
        if settings.sql_user is None or settings.sql_password is None:
            raise DatabaseConfigurationError(
                "SQL_USER and SQL_PASSWORD are required when SQL_AUTH=sql."
            )
        parts.extend(
            (
                f"UID={_brace_value(settings.sql_user)}",
                f"PWD={_brace_value(settings.sql_password.get_secret_value())}",
            )
        )
    return ";".join(parts) + ";"


def open_connection(
    settings: Settings,
    *,
    installed_drivers: Sequence[str] | None = None,
    connect_fn: Callable[..., pyodbc.Connection] | None = None,
    database: str | None = None,
    autocommit: bool = False,
) -> pyodbc.Connection:
    """Open a SQL Server connection and hide driver error details from callers."""
    connection_string = build_connection_string(
        settings,
        installed_drivers=installed_drivers,
        database=database,
    )
    connect = connect_fn or pyodbc.connect
    try:
        return connect(
            connection_string,
            timeout=CONNECTION_TIMEOUT_SECONDS,
            autocommit=autocommit,
        )
    except pyodbc.Error as exc:
        driver = choose_odbc_driver(installed_drivers)
        raise DatabaseConnectionError(
            f"Unable to connect using {driver}. Check SQL_SERVER, SQL_DATABASE, authentication, "
            "and local SQL Server permissions."
        ) from exc


@contextmanager
def transaction(
    settings: Settings,
    *,
    installed_drivers: Sequence[str] | None = None,
    connect_fn: Callable[..., pyodbc.Connection] | None = None,
) -> Iterator[pyodbc.Connection]:
    """Commit on success, roll back on exceptions, and always close the connection."""
    connection = open_connection(
        settings,
        installed_drivers=installed_drivers,
        connect_fn=connect_fn,
    )
    try:
        yield connection
    except BaseException:
        try:
            connection.rollback()
        finally:
            connection.close()
        raise
    else:
        try:
            connection.commit()
        finally:
            connection.close()
