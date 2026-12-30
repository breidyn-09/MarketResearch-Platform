# MarketResearch

I started MarketResearch as a trading bot. After working on an early prototype, I became more interested in a different question: why can a market signal look convincing and still fail? The current repository is my attempt to study that question around EUR/USD.

A chart only tells part of the story. Interest rates, economic releases, news, and the way information arrives can all change how a move should be understood. MarketResearch brings those kinds of evidence into one research cycle so I can see where they agree, where they conflict, and what is still unknown.

## What the current project does

It imports closed EUR/USD candles from MetaTrader 5 and economic or news records from sources such as FRED/ALFRED, the ECB, Eurostat, GDELT, and selected official RSS feeds. The records are stored in SQL Server with timestamps and source links.

A run then gives different parts of the evidence to separate agents: technical, statistical, economic, news, geopolitical, verification, and market regime. Integration builds a shared context from their results, and Analyst writes an explanation from that saved context. If an input is missing or two agents disagree, the result can stay partial or uncertain.

Most agents use explicit rules and calculations. Analyst can use a local Ollama model when one is configured; otherwise, or if a draft fails validation, it uses a deterministic explanation tied to the saved evidence.

The time of each analysis matters. The database and repositories keep track of when information was available, so a historical run can ask what the system could have known at that point. Each run also keeps its agent outputs and evidence references for later inspection.

Verification is still limited. The project can extract some explicit claims and compare them with related reporting, but repeated coverage does not prove a claim is true, and source independence is not always knowable. The agent results are research evidence, not calibrated predictions.

## How the project changed

Some of the images in my portfolio show an earlier prototype in a separate project. That version used moving averages, RSI, volatility, and a demo execution loop. It was where I began, but the rules were too narrow for the questions I wanted to answer. I shifted the project toward researching market context and explaining the evidence behind an assessment.

The code in this repository runs the research cycle. It does not place trades. Historical strategy evaluation and a reliable measure of signal quality still need more work, so I do not present the system as a proven forecasting tool.

## Running it

The project was developed on Windows with Python 3.12, SQL Server, and the Microsoft ODBC Driver. MetaTrader 5 is needed for market-bar ingestion; a FRED API key is needed for FRED data. Copy `.env.example` to `.env` and set local connection details there. Keep credentials out of the repository.

From PowerShell, create a Python environment with `py -3.12 -m venv .venv`, activate it with `.\.venv\Scripts\Activate.ps1`, and install the project using `python -m pip install -e ".[dev,mt5]"`. Copy `.env.example` to `.env` with `Copy-Item .env.example .env`, add your local SQL Server settings, and check the available commands with `python -m marketresearch --help`.

After SQL Server is configured, run these commands in order: `python -m marketresearch migrate`, `python -m marketresearch seed`, `python -m marketresearch ingest-europe`, `python -m marketresearch ingest-fred`, and `python -m marketresearch ingest-events`. FRED ingestion needs an API key in `.env`.

For market bars, open MT5 and set a verified broker timezone in `.env`. Then set an end time in PowerShell with `$end = [DateTimeOffset]::UtcNow.ToString("yyyy-MM-ddTHH:mm:ss'Z'")`. For example, import from `2026-12-01T00:00:00+00:00` using `python -m marketresearch ingest-market --start '2026-12-01T00:00:00+00:00' --end $end`, then run the analysis with `python -m marketresearch run --asset EURUSD --as-of $end --mode LIVE`.

A complete run depends on the database having usable data for the requested time. The integration checks also need a configured local SQL Server and are opt-in; synthetic unit tests do not establish that a live data source or database is working.

## Where to look

The command-line entry point is in `src/marketresearch/cli.py`. Agent responsibilities live in `src/marketresearch/agents/`, and `src/marketresearch/orchestrator/` runs the analysis cycle. Data ingestion is in `src/marketresearch/ingest/`; SQL Server migrations and repositories are in `sql/` and `src/marketresearch/db/`. Tests are under `tests/`.

This is still a work in progress. I am building it to make market evidence easier to examine, not to claim that it can predict every move.
