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

The CLI and package skeleton are in place. Database migrations, source ingestion, and analysis commands will be added in their implementation tasks.
