"""Shared SQL Server repository mechanics. The caller owns the transaction."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import TypeVar

import pyodbc
from pydantic import BaseModel

Model = TypeVar("Model", bound=BaseModel)


class RepositoryIntegrityError(ValueError):
    """A stored record or reference violates the repository contract."""


def utc_milliseconds(value: datetime) -> datetime:
    """Normalize an aware timestamp to the precision of SQL DATETIME2(3)."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("a timezone-aware timestamp is required")
    value = value.astimezone(UTC)
    return value.replace(microsecond=value.microsecond // 1000 * 1000)


def sql_cutoff(value: datetime) -> datetime:
    """Bind an inclusive UTC cutoff to SQL Server's timezone-naive DATETIME2."""
    return utc_milliseconds(value).replace(tzinfo=None)


def _sql_value(value: object) -> object:
    if isinstance(value, datetime):
        normalized = utc_milliseconds(value)
        if normalized != value.astimezone(UTC):
            raise ValueError("stored timestamps must have millisecond precision")
        return normalized.replace(tzinfo=None)
    return value


def _column(field: str) -> str:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", field):
        raise ValueError(f"invalid repository field name: {field}")
    return "".join(part.capitalize() for part in field.split("_"))


def columns_for(model: type[BaseModel], alias: str) -> str:
    """Select model fields under their Python names from a trusted SQL alias."""
    return ", ".join(f"{alias}.[{_column(name)}] AS [{name}]" for name in model.model_fields)


def _read_value(value: object) -> object:
    # Every DATETIME2 column in this database represents UTC.
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return value


def _row_model(model: type[Model], cursor: pyodbc.Cursor, row: pyodbc.Row) -> Model:
    if cursor.description is None:
        raise RepositoryIntegrityError("query did not return column descriptions")
    values = {
        str(column[0]): _read_value(row[index]) for index, column in enumerate(cursor.description)
    }
    return model.model_validate(values)


class Repository:
    """Base for repositories sharing a caller-managed connection and transaction."""

    def __init__(self, connection: pyodbc.Connection) -> None:
        self.connection = connection

    def _one(self, model: type[Model], sql: str, *params: object) -> Model | None:
        cursor = self.connection.cursor()
        try:
            cursor.execute(sql, *params)
            row = cursor.fetchone()
            return None if row is None else _row_model(model, cursor, row)
        finally:
            cursor.close()

    def _all(self, model: type[Model], sql: str, *params: object) -> tuple[Model, ...]:
        cursor = self.connection.cursor()
        try:
            cursor.execute(sql, *params)
            return tuple(_row_model(model, cursor, row) for row in cursor.fetchall())
        finally:
            cursor.close()

    def _insert(
        self,
        table: str,
        record: BaseModel,
        id_column: str,
        unique_fields: tuple[str, ...] = (),
    ) -> int | None:
        """Insert a trusted record, optionally once per natural key."""
        values = record.model_dump(mode="python")
        names = tuple(values)
        columns = ", ".join(f"[{_column(name)}]" for name in names)
        placeholders = ", ".join("?" for _ in names)
        parameters = [_sql_value(values[name]) for name in names]
        if unique_fields:
            predicates = []
            key_parameters = []
            for name in unique_fields:
                value = values[name]
                column = f"[{_column(name)}]"
                if value is None:
                    predicates.append(f"{column} IS NULL")
                else:
                    predicates.append(f"{column} = ?")
                    key_parameters.append(_sql_value(value))
            where = " AND ".join(predicates)
            source = (
                f"SELECT {placeholders} WHERE NOT EXISTS "
                f"(SELECT 1 FROM dbo.[{table}] WITH (UPDLOCK, HOLDLOCK) WHERE {where})"
            )
            parameters.extend(key_parameters)
        else:
            source = f"VALUES ({placeholders})"
        sql = (
            f"INSERT INTO dbo.[{table}] ({columns}) OUTPUT INSERTED.[{_column(id_column)}] {source}"
        )
        cursor = self.connection.cursor()
        try:
            cursor.execute(sql, *parameters)
            row = cursor.fetchone()
            if row is None:
                return None
            value = row[0]
            if not isinstance(value, int):
                raise RepositoryIntegrityError("insert did not return an integer ID")
            return value
        finally:
            cursor.close()

    def _execute(self, sql: str, *params: object) -> None:
        cursor = self.connection.cursor()
        try:
            cursor.execute(sql, *params)
        finally:
            cursor.close()


def require_inserted(value: int | None) -> int:
    """Require an ID from an insert without a duplicate-suppression clause."""
    if value is None:
        raise RepositoryIntegrityError("insert did not return an ID")
    return value
