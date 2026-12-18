# MT5 broker clock verification

## Current observation

The installed terminal is MetaTrader 5 build `5.0.0.6140`. On 2026-12-18 it opened with the MetaQuotes-Demo profile and an EURUSD H1 chart, but its Journal reported `authorization failed (Old version)` and the connection indicator showed `0 / 0 Kb`. No usable live quote history was available, so the broker's chart-time offset has **not** been measured and `MT5_BROKER_TIME_ZONE` must remain unset until the terminal connects successfully.

The MQL5 Python reference says that `copy_rates_range` accepts UTC bounds and returns bar times in UTC. The adapter converts the returned Unix seconds directly to UTC and does not subtract a guessed broker offset. The broker's chart timezone and the offset effective at each bar open are stored separately for audit. See the [official `copy_rates_range` reference](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesrange_py).

## Verification steps after the terminal connects

1. Update the installed MT5 terminal and sign in through the terminal itself to a demo account. Do not put account passwords in `.env` or the project.
2. Confirm the Journal has no authorization failure and the connection indicator shows received data. Confirm the actual broker/server name and the exact EURUSD symbol shown in Market Watch.
3. Identify the broker's IANA timezone from its documentation or support. Compare several closed M5 and H1 candle labels on the MT5 chart to the Python output and an independent UTC clock. Match OHLC values as well as candle times.
4. Record the chart-server offset from UTC and repeat for winter and summer historical dates to verify any DST change. Only then set `MT5_BROKER_TIME_ZONE` to the verified IANA timezone in the local `.env`.
5. Install the optional package, apply migration 001c, and ingest a short range. Inspect `BarOpenTimeUtc`, `KnownTimeUtc`, `BrokerTimeZone`, `BrokerUtcOffsetMinutes`, and OHLC values in `dbo.MarketData`. Verify rerunning the same range reports duplicates and inserts no second copy.

Until those steps pass with the user's connected demo feed, the clock conversion and DST handling have synthetic test coverage only; they are not recorded as verified against the broker.
