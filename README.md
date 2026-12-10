# DaveyBitcoins-Website

## Recover a missed breadth publish

The EMA workflow checks the NYSE calendar and uses the New York session date, not
the UTC calendar date. Its stock-capture job saves the exact TradingView CSV and a
manifest (session, UTC capture timestamp, SHA-256, universe size and SMA coverage)
as a 30-day Actions artifact before starting optional work. This is a
completed-session capture, not independent proof of the vendor's close timestamp.

The publish job uses those exact bytes. If it fails, use **Re-run failed jobs**,
not **Re-run all jobs**, to use the retained artifact without querying live stocks
again. A verified older artifact can fill its original archive date without
resetting the current scanner. The four scheduled slots include two late retries
before New York midnight. GitHub can still delay or drop runs; if no valid capture
survives, leave the date missing. The next morning's live quotes are not backfill.

Every new sample requires 300 distinct eligible stocks and 270 valid observations
for each of the four moving averages. The percentages still use the actual valid
denominator. If the check fails, leave the last published date intact and keep BTC
updates independent; the scheduled workflow's exact-session check reports the gap.
