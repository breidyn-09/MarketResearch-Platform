"""Basic package scaffold checks."""

import pytest

from marketresearch import __version__
from marketresearch.cli import _parse_aware_datetime, build_parser


def test_package_exposes_version() -> None:
    assert __version__ == "0.1.0"


def test_cli_parser_has_expected_program_name() -> None:
    assert build_parser().prog == "marketresearch"


def test_cli_parser_includes_fred_vintage_ingestion() -> None:
    args = build_parser().parse_args(["ingest-fred"])

    assert args.command == "ingest-fred"


def test_cli_parses_timezone_aware_market_ingestion_range() -> None:
    args = build_parser().parse_args(
        [
            "ingest-market",
            "--start",
            "2025-01-02T12:00:00Z",
            "--end",
            "2025-01-02T13:00:00+00:00",
        ]
    )

    assert args.start.isoformat() == "2025-01-02T12:00:00+00:00"
    assert args.end.isoformat() == "2025-01-02T13:00:00+00:00"


def test_cli_rejects_naive_ingestion_timestamp() -> None:
    import argparse

    with pytest.raises(argparse.ArgumentTypeError, match="include a timezone"):
        _parse_aware_datetime("2025-01-02T12:00:00")


def test_cli_parses_cutoff_for_database_analysis_run() -> None:
    args = build_parser().parse_args(
        [
            "run",
            "--asset",
            "EURUSD",
            "--as-of",
            "2026-12-18T12:00:00Z",
        ]
    )

    assert args.asset == "EURUSD"
    assert args.as_of.isoformat() == "2026-12-18T12:00:00+00:00"
    assert args.mode == "BACKTEST"


def test_cli_requires_timezone_for_analysis_run() -> None:
    import argparse

    with pytest.raises(argparse.ArgumentTypeError, match="include a timezone"):
        _parse_aware_datetime("2026-12-18T12:00:00")
