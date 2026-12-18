# MT5 demo feed and broker clock check

## Current observation

On 2026-12-18, MetaTrader 5 showed an active Exness demo account on `Exness-MT5Trial11`, with EURUSD quotes arriving. The Python API did not expose the exact symbol `EURUSD`; `symbols_get("EURUSD*")` returned the broker symbol `EURUSDm`. The adapter now selects that unique suffix while recording the data under the project's canonical `EURUSD` asset. It stops with an ambiguity error if a broker exposes more than one matching symbol.

The read-only ingestion ran over `2026-12-16T00:00:00Z` through `2026-12-17T00:00:00Z` with `MT5_BROKER_TIME_ZONE=Etc/UTC`. It inserted 420 closed bars:

| Timeframe | Bars inserted | Replay duplicates |
| --- | ---: | ---: |
| M5 | 289 | 289 |
| M15 | 97 | 97 |
| H1 | 25 | 25 |
| H4 | 7 | 7 |
| D1 | 2 | 2 |
| **Total** | **420** | **420** |

No open bars were skipped for this range. Replaying the same range inserted zero new rows and reported 420 duplicates, confirming persistence and the SQL natural key. No trade operations were made.

Exness documents its MetaTrader server clock as GMT+0, so `Etc/UTC` was used for this account. The chart Data Window and stored database rows matched at both tested timeframes:

| Timeframe | Bar open time shown in MT5 | OHLC shown in MT5 | Database comparison |
| --- | --- | --- | --- |
| H1 | 2026-12-16 13:00 UTC | 1.07060 / 1.07126 / 1.06998 / 1.07054 | Exact match |
| M5 | 2026-12-16 14:50 UTC | 1.07057 / 1.07058 / 1.07016 / 1.07053 | Exact match |

This confirms the broker chart clock and stored UTC bar-open times for these samples. It is a spot check, not a verification across other dates or seasonal clock transitions. The official [Exness timezone guidance](https://get.exness.help/hc/en-us/articles/360014390760-What-is-the-default-timezone-set-for-MetaTrader) and [MQL5 `copy_rates_range` reference](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesrange_py) describe the server clock and UTC timestamps respectively.

## Repeat the check

To repeat, open the `EURUSDm` H1 or M5 chart in MT5, select a closed candle in the imported range, and compare its label and OHLC with the matching canonical `EURUSD` row in `dbo.MarketData`. For the verified GMT+0 server, the displayed candle time equals `BarOpenTimeUtc`; `KnownTimeUtc` is the candle close time.

The connector requires a demo account and performs read-only market-data calls. Keep trading passwords in MT5; do not put them in `.env` or the repository.
