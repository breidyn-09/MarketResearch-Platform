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

## Current command

```powershell
python -m marketresearch --version
```

The CLI and package skeleton are in place. Database migrations, source ingestion, and analysis commands will be added in their implementation tasks.
