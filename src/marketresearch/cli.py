"""Command-line entry point for MarketResearch."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

import pyodbc

from marketresearch import __version__
from marketresearch.config.settings import load_settings
from marketresearch.db.connection import DatabaseConnectionError
from marketresearch.db.migrate import migrate_database
from marketresearch.db.seed import seed_database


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
        print("Database migrations 001, 001a, and 001b applied (or already up to date).")
        return 0
    if args.command == "seed":
        try:
            seed_database(load_settings())
        except (DatabaseConnectionError, ValueError, RuntimeError, pyodbc.Error) as exc:
            parser.exit(1, f"{parser.prog}: seed failed: {exc}\n")
        print("EURUSD and initial source records are present.")
        return 0

    parser.print_help()
    return 0
