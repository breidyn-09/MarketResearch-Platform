"""Command-line entry point for MarketResearch."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from datetime import UTC, datetime

import pyodbc

from marketresearch import __version__
from marketresearch.config.settings import load_settings
from marketresearch.db.connection import DatabaseConnectionError
from marketresearch.db.migrate import migrate_database
from marketresearch.db.seed import seed_database
from marketresearch.ingest.economic_europe import ingest_europe_database
from marketresearch.ingest.economic_fred import ingest_fred_database
from marketresearch.ingest.events import ingest_events_database
from marketresearch.ingest.market import ingest_market_database
from marketresearch.orchestrator.service import run_database_cycle


def _parse_aware_datetime(value: str) -> datetime:
    """Parse an ISO 8601 timestamp with an explicit timezone offset."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("use an ISO 8601 timestamp with a timezone") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise argparse.ArgumentTypeError("timestamp must include a timezone, such as +00:00")
    return parsed.astimezone(UTC)


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line argument parser."""
    parser = argparse.ArgumentParser(
        prog="marketresearch",
        description="Auditable, multi-dimensional EURUSD market research.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    subcommands = parser.add_subparsers(dest="command")
    subcommands.add_parser("migrate", help="create the database and apply SQL migrations")
    subcommands.add_parser("seed", help="insert the initial EURUSD asset and data sources")
    market_ingest = subcommands.add_parser(
        "ingest-market", help="ingest closed EURUSD bars from an MT5 demo terminal"
    )
    market_ingest.add_argument("--start", required=True, type=_parse_aware_datetime)
    market_ingest.add_argument("--end", required=True, type=_parse_aware_datetime)
    subcommands.add_parser("ingest-fred", help="ingest US economic series and historical vintages")
    subcommands.add_parser(
        "ingest-europe", help="ingest euro area policy rates and HICP inflation"
    )
    subcommands.add_parser(
        "ingest-events", help="discover recent GDELT and official RSS news"
    )
    run = subcommands.add_parser(
        "run", help="load SQL snapshots, run all research agents, and save the explanation"
    )
    run.add_argument("--asset", required=True)
    run.add_argument("--as-of", required=True, type=_parse_aware_datetime)
    run.add_argument("--mode", choices=("LIVE", "BACKTEST"), default="BACKTEST")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command-line interface."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "migrate":
        try:
            migrate_database(load_settings())
        except (DatabaseConnectionError, ValueError, RuntimeError, pyodbc.Error) as exc:
            parser.exit(1, f"{parser.prog}: migration failed: {exc}\n")
        print(
            "Database migrations 001, 001a, 001b, and 001c applied "
            "(or already up to date)."
        )
        return 0
    if args.command == "seed":
        try:
            seed_database(load_settings())
        except (DatabaseConnectionError, ValueError, RuntimeError, pyodbc.Error) as exc:
            parser.exit(1, f"{parser.prog}: seed failed: {exc}\n")
        print("EURUSD and initial source records are present.")
        return 0
    if args.command == "ingest-market":
        try:
            summary = ingest_market_database(load_settings(), args.start, args.end)
        except (DatabaseConnectionError, ValueError, RuntimeError, pyodbc.Error) as exc:
            parser.exit(1, f"{parser.prog}: market ingestion failed: {exc}\n")
        print(
            "MT5 market ingestion complete: "
            f"inserted={summary.bars_inserted}, duplicates={summary.duplicates}, "
            f"open_skipped={summary.open_bars_skipped}"
        )
        for result in summary.timeframes:
            print(
                f"{result.timeframe}: inserted={result.bars_inserted}, "
                f"duplicates={result.duplicates}, open_skipped={result.open_bars_skipped}"
            )
        return 0
    if args.command == "ingest-fred":
        try:
            fred_summary = ingest_fred_database(load_settings())
        except (DatabaseConnectionError, ValueError, RuntimeError, pyodbc.Error) as exc:
            parser.exit(1, f"{parser.prog}: FRED ingestion failed: {exc}\n")
        print(
            "FRED ingestion complete: "
            f"inserted={fred_summary.observations_inserted}, duplicates={fred_summary.duplicates}, "
            f"missing_values_skipped={fred_summary.missing_values_skipped}"
        )
        for fred_result in fred_summary.series:
            print(
                f"{fred_result.series_id}: received={fred_result.observations_received}, "
                f"inserted={fred_result.observations_inserted}, "
                f"duplicates={fred_result.duplicates}, "
                f"missing_values_skipped={fred_result.missing_values_skipped}"
            )
        return 0
    if args.command == "ingest-europe":
        try:
            europe_summary = ingest_europe_database(load_settings())
        except (DatabaseConnectionError, ValueError, RuntimeError, pyodbc.Error) as exc:
            parser.exit(1, f"{parser.prog}: European economic ingestion failed: {exc}\n")
        print(
            "European economic ingestion complete: "
            f"inserted={europe_summary.observations_inserted}, "
            f"duplicates={europe_summary.duplicates}, "
            f"missing_values_skipped={europe_summary.missing_values_skipped}"
        )
        for europe_result in europe_summary.series:
            print(
                f"{europe_result.provider_series_code}: "
                f"received={europe_result.observations_received}, "
                f"inserted={europe_result.observations_inserted}, "
                f"duplicates={europe_result.duplicates}, "
                f"missing_values_skipped={europe_result.missing_values_skipped}"
            )
        return 0
    if args.command == "ingest-events":
        try:
            event_summary = ingest_events_database(load_settings())
        except (DatabaseConnectionError, ValueError, RuntimeError, pyodbc.Error) as exc:
            parser.exit(1, f"{parser.prog}: event ingestion failed: {exc}\n")
        print(
            "News ingestion complete: "
            f"inserted={event_summary.events_inserted}, "
            f"duplicate_events={event_summary.duplicate_events}, "
            f"sources_added={event_summary.sources_inserted}, "
            f"duplicate_sources={event_summary.duplicate_sources}, "
            f"entity_links_added={event_summary.entity_links_inserted}, "
            f"failed_streams={event_summary.failed_streams}"
        )
        for stream in event_summary.streams:
            suffix = f" error={stream.error}" if stream.error else ""
            if stream.truncated:
                suffix += " truncated_at_limit=true"
            print(f"{stream.source_name}: received={stream.articles_received}{suffix}")
        return 2 if event_summary.failed_streams else 0
    if args.command == "run":
        try:
            report = run_database_cycle(
                load_settings(),
                asset=args.asset,
                as_of=args.as_of,
                mode=args.mode,
            )
        except (DatabaseConnectionError, ValueError, RuntimeError, pyodbc.Error) as exc:
            parser.exit(1, f"{parser.prog}: analysis run failed: {exc}\n")
        cycle = report.cycle
        state = (
            cycle.market_context.overall_state
            if cycle.market_context is not None
            else "UNAVAILABLE"
        )
        print(
            f"Analysis run reconstructed: run_id={report.run_id}, mode={report.mode}, "
            f"status={cycle.run.status}, state={state}"
        )
        if cycle.final_analysis is not None:
            print(cycle.final_analysis.text)
        else:
            print("FinalAnalysis is unavailable; inspect the saved partial agent results.")
        return 2 if cycle.run.status == "FAILED" else 0

    parser.print_help()
    return 0
