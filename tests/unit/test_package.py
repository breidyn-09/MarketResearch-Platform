"""Basic package scaffold checks."""

from marketresearch import __version__
from marketresearch.cli import build_parser


def test_package_exposes_version() -> None:
    assert __version__ == "0.1.0"


def test_cli_parser_has_expected_program_name() -> None:
    assert build_parser().prog == "marketresearch"
