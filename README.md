# MarketResearch

MarketResearch is a Python project for investigating EURUSD market behavior. Its goal is to combine price history, economic releases and news evidence to study when signals are useful, where they disagree, and how much uncertainty remains.

## Project status

This revision includes market and economic data ingestion, GDELT and official RSS discovery, SQL Server storage, and a staged multi-agent analysis cycle. The agents produce an evidence-linked market context and explanation. Historical strategy evaluation remains in development.

The project began as an experimental trading bot. As I worked on it, I became more interested in understanding why signals fail and how to evaluate evidence across changing market conditions.

## What is implemented here

- **Market data** — import closed EURUSD bars from a connected MetaTrader 5 demo terminal.
- **Economic data** — ingest US series and their historical vintages from FRED/ALFRED, plus euro-area rates and inflation data.
- **Time-aware storage** — retain timestamps and source links in SQL Server so historical queries can respect what was known at a cutoff.
- **Validation** — unit, integration and temporal-leakage tests cover the data contracts and storage behavior. Live integration tests require local services.

## Research cycle

After configuring SQL Server and importing the required data, the CLI can load a time-qualified snapshot and run the research agents.

```powershell
$cutoff = [DateTimeOffset]::UtcNow.ToString("yyyy-MM-ddTHH:mm:ss'Z'")
python -m marketresearch run --asset EURUSD --as-of $cutoff --mode LIVE
```

The cycle combines technical, economic, statistical, news, geopolitical, verification and regime outputs through Integration and Analyst. These outputs can be partial when evidence is missing. This revision does not submit orders.
## Explore the code

| Area | Location |
| --- | --- |
| CLI | [`src/marketresearch/cli.py`](src/marketresearch/cli.py) |
| Data ingestion | [`src/marketresearch/ingest/`](src/marketresearch/ingest/) |
| Database and migrations | [`src/marketresearch/db/`](src/marketresearch/db/) and [`sql/`](sql/) |
| Typed data contracts | [`src/marketresearch/schemas/`](src/marketresearch/schemas/) |
| Tests | [`tests/`](tests/) |

## Run locally

Requirements include Windows, Python 3.11 or 3.12, SQL Server and Microsoft ODBC Driver 17 or 18. From the repository root in PowerShell

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
Copy-Item .env.example .env
python -m marketresearch --help
```

Set the SQL connection values in your local `.env` before using database commands. FRED ingestion needs a FRED API key. MT5 ingestion additionally requires the `.[mt5]` extra, a connected demo terminal and the broker's verified timezone.

```powershell
python -m marketresearch migrate
python -m marketresearch seed
python -m pytest -q tests/unit tests/leakage
```

The migration and seed commands write to the configured `MarketResearch` database. Integration tests are opt-in; see the project documentation for their environment flags.

## Development notes

See [data sources](docs/data_sources.md), [environment checks](docs/environment_check.md) and [MT5 clock checks](docs/mt5_clock_check.md) for source details and documented checks. Historical data availability and broker-specific timestamps are important limitations when interpreting results.

<details>
<summary>Technical reference and integration checks</summary>

## Data contracts

The Pydantic v2 contracts live in `src/marketresearch/schemas/`. They cover technical, economic, news, geopolitical, verification, statistical, regime, context, final analysis, and future trade proposal data. Contracts reject unknown fields, freeze model attributes, and use tuples for ordered collections. Timestamps must include a timezone and are normalized to UTC.

Evidence references include `known_time_utc`. Agent results and market contexts reject evidence known after their `as_of_utc` cutoff. A context other than `INSUFFICIENT_DATA` requires an `OK` Technical output. A final analysis must be validated with its matching market context so every claim can be checked against the available references.

```python
from marketresearch.schemas import FinalAnalysis

analysis = FinalAnalysis.model_validate(payload, context={"market_context": market_context})
restored = FinalAnalysis.model_validate_json(
    analysis.model_dump_json(), context={"market_context": market_context}
)
```

Probability and confidence values use the 0–1 scale, bias uses −1–1, and RSI, trend strength, and ATR percentile use 0–100. Economic values and proposal prices use `Decimal` and serialize to JSON strings to preserve precision. Proposal contracts do not execute orders.

Run the synthetic contract tests with `python -m pytest -q tests/unit/test_synthetic_contracts.py`.

## Apply the core database schema

The migrations create the `MarketResearch` database if needed, apply the 22-table core schema, and record when event-source, entity, and asset links became known. The original migration checks that every inventoried legacy table is empty and that no unexpected user tables exist before replacing them. Migration `001a` timestamps existing event links at migration time because their earlier availability cannot be recovered. Migration `001b` adds a JSON snapshot that preserves each new `AgentResult` exactly alongside its indexed SQL fields. Migration `001c` adds the IANA broker timezone and UTC offset used for each new market bar. Old bars retain `NULL` because their original broker clock cannot be reconstructed. Re-running the command is safe after all migrations have been recorded.

Run this from PowerShell:

```powershell
& '.\.venv\Scripts\python.exe' -m marketresearch migrate
```

The opt-in integration check applies the migrations twice and checks the tables, foreign keys, check constraints, event-link timestamps, and migration records:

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

## Time-qualified repositories

T07 provides repositories for market bars, economic observations and releases, events and their links, analysis runs, agent outputs, market contexts, signal definitions and signals, and outcomes. Repository reads require a timezone-aware `as_of` timestamp. They bind its UTC value directly to SQL Server predicates. Market bars must be closed. Economic observations select the latest vintage that was known by the cutoff. Event links carry their own `KnownTimeUtc` so a later source, entity, or asset association stays out of earlier analysis.

Pass an open `pyodbc.Connection` to a repository. The calling code owns its transaction and connection. This keeps all writes in one run atomic and lets integration checks roll synthetic rows back. New agent outputs verify every evidence ID and its stored availability time before saving. Contexts check their run, cutoff, inputs, and evidence. Signals require a frozen definition, and outcomes require their evaluation horizon to have elapsed.

The read-only SQL cutoff test can run without SQL Server using `python -m pytest -q tests/leakage`. The opt-in integration test creates synthetic database rows inside one transaction and rolls them back afterward:

```powershell
$env:MARKETRESEARCH_RUN_REPOSITORY_INTEGRATION = '1'
& '.\.venv\Scripts\python.exe' -m pytest -q tests\integration\test_repository_cutoffs.py
```

## T08 analysis memory

`MemoryManager` coordinates run creation, exact agent-result snapshots, evidence links, market contexts, and reconstruction by `run_id`. It receives an open `pyodbc.Connection`; the caller applies migrations and owns the connection and transaction. Reconstruction respects the supplied `as_of` cutoff and returns the run, visible agent outputs, and saved context. For outputs created before migration `001b`, the manager reconstructs from the SQL fields because no original JSON snapshot exists, so values rounded by SQL cannot be recovered exactly.

The SQL Server repository integration check saves a synthetic cycle with confidence and bias beyond SQL's four-decimal precision, verifies exact reconstruction, and checks the earlier cutoff:

```powershell
$env:MARKETRESEARCH_RUN_REPOSITORY_INTEGRATION = '1'
& '.\.venv\Scripts\python.exe' -m pytest -q tests\integration\test_repository_cutoffs.py
```

## T09 HTTP source base

`marketresearch.sources.HttpClient` uses the Python standard library and supports explicit timeouts, bounded exponential retries for transient network failures and HTTP statuses, and `Retry-After`. Retries are limited to idempotent read methods. Requests are paced per host at one request per second by default, configurable for stricter source limits. Logs include method, host, status, attempts, and elapsed time without recording URLs, query parameters, headers, or response bodies.

All source-client tests use a synthetic transport and `.invalid` URLs; they do not contact external services:

```powershell
& '.\.venv\Scripts\python.exe' -m pytest -q tests\unit\test_synthetic_http_sources.py
```

## T10 MT5 market ingestion

The `MetaTrader5` package is an optional Windows-only extra. Install it in the project environment with `python -m pip install -e ".[mt5]"`. Set `MT5_PATH` if the terminal is installed outside its normal location. Exness documents its MT4/MT5 server clock as GMT+0, so an Exness demo uses `Etc/UTC` for `MT5_BROKER_TIME_ZONE`. The live T10 check matched MT5 chart labels and OHLC against imported H1 and M5 bars; this spot check does not cover other dates or seasonal clock transitions. The adapter prefers an exact symbol such as `EURUSD`; when the broker adds a suffix, it accepts a single matching symbol such as `EURUSDm` and stops if the match is ambiguous.

The official MT5 Python reference says `copy_rates_range` takes UTC datetimes and returns bar times in UTC. The adapter therefore interprets the returned Unix timestamp directly as UTC. The ingestion layer separately stores the broker chart timezone and its per-bar UTC offset, including DST changes. See [`docs/mt5_clock_check.md`](docs/mt5_clock_check.md) for the live terminal check and sample comparisons.

After configuring a verified timezone, a range can be ingested with the read-only demo connector:

```powershell
$env:MT5_BROKER_TIME_ZONE = '<verified IANA timezone>'
& '.\.venv\Scripts\python.exe' -m marketresearch ingest-market `
  --start '2026-12-17T00:00:00+00:00' `
  --end '2026-12-18T18:00:00+00:00'
```

The command covers M5, M15, H1, H4, and D1, skips bars that have not closed by the current UTC cutoff, records close time as `KnownTimeUtc`, and relies on the SQL natural key to suppress replay duplicates. Synthetic tests cover UTC normalization, DST day lengths, open-bar filtering, replay behavior, demo-account checks, and connection failures without using real market data:

```powershell
& '.\.venv\Scripts\python.exe' -m pytest -q tests\unit\test_synthetic_mt5_market_ingest.py
```

## T11 FRED and ALFRED economic ingestion

Create a FRED account and request an API key using the [official FRED API key page](https://fred.stlouisfed.org/docs/api/api_key.html). Configure `FRED_API_KEY` in the local `.env` file; do not paste the key into source code or commit it. Run from PowerShell after `seed` has created the source row:

```powershell
& '.\.venv\Scripts\python.exe' -m marketresearch ingest-fred
```

The command downloads `CPIAUCSL`, `UNRATE`, `PAYEMS`, `FEDFUNDS`, and `GDPC1`, including the historical FRED/ALFRED versions for each observation, and stores them idempotently in `dbo.EconomicObservations`. FRED reports vintage dates rather than intraday release times, so `KnownTimeUtc` is set to the end of the UTC day shown by `realtime_start`. See [`docs/data_sources.md`](docs/data_sources.md) for the cutoff rule and official API references. The opt-in SQL/API integration check requires a real key in `.env` and `MARKETRESEARCH_RUN_FRED_INTEGRATION=1`; it uses real FRED values and rolls back its SQL rows.

Live verification on 2026-12-18 stored 24,114 observations across the five series. Re-running the command added no rows, and the real-vintage SQL/API integration check passed (`1 passed`). The first download skipped 239 missing GDPC1 values returned by FRED. Counts and the cutoff convention are recorded in [`docs/data_sources.md`](docs/data_sources.md).

## T12 European rates and inflation

After `seed`, fetch the three ECB key interest rates and Eurostat euro area HICP inflation from PowerShell:

```powershell
& '.\.venv\Scripts\python.exe' -m marketresearch ingest-europe
```

The command needs no API keys. The ECB rate series use their effective date at end of UTC day. Eurostat does not provide vintages for these observations, so the imported history is marked available at retrieval time; unchanged rows are skipped on replay. To verify the live public API responses, set `$env:MARKETRESEARCH_RUN_EUROPE_INTEGRATION = '1'` and run `& '.\.venv\Scripts\python.exe' -m pytest -q tests\integration\test_european_economic_sources.py`. See [`docs/data_sources.md`](docs/data_sources.md) for the series codes, flags, and historical cutoff limitation.

Live verification on 2026-12-18 inserted 27,923 observations into SQL Server (three ECB rates and 312 Eurostat HICP months). Replaying the download inserted zero rows. The opt-in live test passed (`1 passed`); the full local suite reported `120 passed, 6 skipped`, Ruff and mypy passed. See [`docs/environment_check.md`](docs/environment_check.md) for per-series counts and period ranges.

</details>
