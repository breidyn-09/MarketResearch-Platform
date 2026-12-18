# MarketResearch

Python system for auditable, multi-dimensional EURUSD research. The implementation follows the staged plan in the technical brief and does not send trades.

## Environment

- Windows
- Python 3.11 or 3.12
- SQL Server with the Microsoft ODBC Driver 17 or 18

Python 3.12.10 is installed on the development machine. The environment check is recorded in [`docs/environment_check.md`](docs/environment_check.md).

## Set up a development environment

From this directory, create and activate a virtual environment, then install the package and development tools:

```powershell
& 'C:\Users\Lenovo\AppData\Local\Programs\Python\Python312\python.exe' -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

Copy `.env.example` to `.env` and fill in local settings when they are needed. Keep `.env` out of version control.

`SQL_SERVER` is required when loading runtime settings. `SQL_AUTH` accepts `windows` or `sql`; SQL authentication also requires `SQL_USER` and `SQL_PASSWORD`. The application behavior defaults live in `src/marketresearch/config/default.yaml`. They are validated and serialized as canonical JSON so the same configuration produces the same SHA-256 hash. Credentials and API keys are not part of that hash.

The local `.env` is configured for the verified instance `.\SQLSERVER2026` with Windows Authentication and the `MarketResearch` database.

## Verify the SQL connection

From PowerShell:

```powershell
Set-Location 'C:\Users\Lenovo\Documents\Codex\2026-12-17\hol\MarketResearch'
$env:MARKETRESEARCH_RUN_INTEGRATION = '1'
& '.\.venv\Scripts\python.exe' -m pytest -q tests\integration\test_db_connection.py
```

This runs a read-only `SELECT 1` using the real local SQL Server connection.

## Current command

```powershell
python -m marketresearch --version
```

The CLI currently supports the `migrate` command. Source ingestion and analysis commands will be added in later implementation tasks.

## Apply the core database schema

The first migration creates the `MarketResearch` database if needed and applies the 22-table core schema. The existing nine legacy tables were inventoried with zero rows. Before dropping them, the migration checks again that every legacy table is empty and that no unexpected user tables exist; it stops without changing the schema if either check fails. Re-running the command is safe after migration 001 has been recorded.

Run this from PowerShell:

```powershell
Set-Location 'C:\Users\Lenovo\Documents\Codex\2026-12-17\hol\MarketResearch'
& '.\.venv\Scripts\python.exe' -m marketresearch migrate
```

The opt-in integration check applies the migration twice and checks the tables, foreign keys, check constraints, and migration record:

```powershell
$env:MARKETRESEARCH_RUN_MIGRATION_INTEGRATION = '1'
& '.\.venv\Scripts\python.exe' -m pytest -q tests\integration\test_migrations.py
```

## Seed initial reference data

After migration, insert the `EURUSD` asset and the officially documented providers and RSS feeds. This command is idempotent and leaves existing rows and operator-set active flags unchanged. See [`docs/data_sources.md`](docs/data_sources.md) for the sources and verification notes.

```powershell
& '.\.venv\Scripts\python.exe' -m marketresearch seed
```

The opt-in integration check runs the seed twice and verifies the asset and source registry:

```powershell
$env:MARKETRESEARCH_RUN_SEED_INTEGRATION = '1'
& '.\.venv\Scripts\python.exe' -m pytest -q tests\integration\test_seed_integration.py
```
