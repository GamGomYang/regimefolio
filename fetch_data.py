"""Fetch daily data needed for the Inflation Compass backtest and store in SQLite."""

import hashlib
import json
import re
import sqlite3
import warnings
import vintages
import io
from urllib.request import urlopen

import numpy as np
from safety import SafetyError, utc
from pathlib import Path

import pandas as pd
import yfinance as yf

DATA_DIR = Path(__file__).parent / "data"
DB_PATH = DATA_DIR / "inflation_compass.db"

TICKERS = ["SPY", "XLE", "XLK", "XLU", "XLP", "IEF", "XLI", "XLF", "XLB", "XLV"]
FRED_SERIES = "T5YIE"

SCHEMA = """
CREATE TABLE IF NOT EXISTS prices (
    date TEXT NOT NULL,
    ticker TEXT NOT NULL,
    close REAL NOT NULL,
    PRIMARY KEY (date, ticker)
);
CREATE TABLE IF NOT EXISTS fred_series (
    date TEXT NOT NULL,
    series_id TEXT NOT NULL,
    value REAL NOT NULL,
    PRIMARY KEY (date, series_id)
);
"""


def fetch_prices(tickers, start="1998-01-01"):
    raw = yf.download(tickers, start=start, auto_adjust=True, group_by="ticker", progress=False, timeout=15)
    closes = pd.DataFrame({t: raw[t]["Close"] for t in tickers})
    closes.index.name = "Date"
    return closes.dropna(how="all")


def fetch_fred_series(series_id):
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
    with urlopen(url, timeout=15) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise SafetyError("FRED_RESPONSE_TOO_LARGE")
    df = pd.read_csv(io.BytesIO(raw), na_values=".")
    if list(df.columns) not in (["observation_date", series_id], ["DATE", series_id]):
        raise SafetyError("FRED_SERIES_MISMATCH")
    df.columns = ["Date", series_id]
    df["Date"] = pd.to_datetime(df["Date"])
    return df.set_index("Date")[series_id]


def fred_latest_edition(page, series_id, series):
    """Match the dated observation displayed on the FRED dataset page to its CSV."""
    html = page.decode("utf-8")
    scripts = re.findall(r'<script type="application/ld\+json">\s*(.*?)\s*</script>', html, re.S)
    datasets = [json.loads(script) for script in scripts]
    expected_url = f"https://fred.stlouisfed.org/series/{series_id}"
    matches = [d for d in datasets if isinstance(d, dict) and d.get("@type") == "Dataset"
               and d.get("alternateName") == series_id
               and d.get("distribution", {}).get("contentUrl") == expected_url]
    observations = set(re.findall(
        r'(\d{4}-\d{2}-\d{2}):\s*<span class="series-meta-observation-value">([-+\d.]+)</span>',
        html,
    ))
    if len(matches) != 1 or len(observations) != 1 or not matches[0].get("dateModified"):
        raise SafetyError("FRED_EDITION_UNAVAILABLE")
    day, text = observations.pop()
    valid = series.dropna()
    if valid.empty or pd.Timestamp(day) != valid.index.max() or float(text) != valid.loc[day]:
        raise SafetyError("FRED_EDITION_MISMATCH")
    return day, float(text), utc(matches[0]["dateModified"])


def refresh_fred_series(conn, series_id):
    series = fetch_fred_series(series_id)
    upsert_fred_series(conn, series_id, series)
    url = f"https://fred.stlouisfed.org/series/{series_id}"
    try:
        with urlopen(url, timeout=15) as response:
            page = response.read(2_000_001)
        received = utc()
        if len(page) > 2_000_000:
            raise SafetyError("FRED_RESPONSE_TOO_LARGE")
        day, value, published = fred_latest_edition(page, series_id, series)
        if published > received:
            raise SafetyError("INVALID_PUBLICATION_ORDER")
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        warnings.warn(f"FRED edition evidence unavailable for {series_id} ({type(exc).__name__})",
                      RuntimeWarning, stacklevel=2)
        return series
    # Keep the exact page supporting this edition and its first local receipt.
    conn.execute("""CREATE TABLE IF NOT EXISTS fred_edition_pages(
        symbol TEXT NOT NULL, day TEXT NOT NULL, value REAL NOT NULL,
        published_ns INTEGER NOT NULL, received_ns INTEGER NOT NULL,
        url TEXT NOT NULL, sha256 TEXT NOT NULL, page BLOB NOT NULL,
        PRIMARY KEY(symbol, day, value, published_ns))""")
    inserted = conn.execute("INSERT OR IGNORE INTO fred_edition_pages VALUES(?,?,?,?,?,?,?,?)",
                            (series_id, day, value, published.value, received.value, url,
                             hashlib.sha256(page).hexdigest(), page))
    if inserted.rowcount:
        vintages.record(conn, "fred", [(day, series_id, value)], published, received)
    return series


def upsert_prices(conn, prices, *, published_at=None, received_at=None):
    if prices.empty or not prices.index.is_unique or not prices.columns.is_unique:
        raise SafetyError("INVALID_PRICE_BATCH")
    values = prices.to_numpy(dtype=float)
    if np.isinf(values).any() or (values <= 0).any():
        raise SafetyError("INVALID_PRICE_BATCH")
    long = prices.reset_index().melt(id_vars="Date", var_name="ticker", value_name="close")
    long = long.dropna(subset=["close"])
    long["date"] = long["Date"].dt.strftime("%Y-%m-%d")
    rows = list(long[["date", "ticker", "close"]].itertuples(index=False, name=None))
    vintages.record(conn,'adjusted_close',rows,published_at,received_at)
    conn.executemany("INSERT OR REPLACE INTO prices (date, ticker, close) VALUES (?, ?, ?)", rows)
    record_ingestion(conn, "yahoo", "adjusted_close", prices.index.max())


def upsert_fred_series(conn, series_id, series, *, published_at=None, received_at=None):
    if series.dropna().empty or not series.index.is_unique or np.isinf(series.to_numpy(dtype=float)).any():
        raise SafetyError("INVALID_FRED_BATCH")
    df = series.dropna().reset_index()
    df.columns = ["Date", "value"]
    df["date"] = df["Date"].dt.strftime("%Y-%m-%d")
    rows = [(d, series_id, v) for d, v in zip(df["date"], df["value"])]
    vintages.record(conn,'fred',rows,published_at,received_at)
    conn.executemany("INSERT OR REPLACE INTO fred_series (date, series_id, value) VALUES (?, ?, ?)", rows)
    record_ingestion(conn, "fred", series_id, series.dropna().index.max())


def main():
    DATA_DIR.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA)

    prices = fetch_prices(TICKERS)
    upsert_prices(conn, prices)
    print(f"prices: {prices.index.min().date()} ~ {prices.index.max().date()}")
    for t in TICKERS:
        first_valid = prices[t].first_valid_index()
        print(f"  {t}: from {first_valid.date() if first_valid is not None else 'N/A'}")

    t5yie = refresh_fred_series(conn, FRED_SERIES)
    print(f"{FRED_SERIES}: {t5yie.dropna().index.min().date()} ~ {t5yie.dropna().index.max().date()}")

    conn.commit()
    conn.close()
    print(f"saved to {DB_PATH}")


def record_ingestion(conn, source, kind, observed):
    conn.execute("""CREATE TABLE IF NOT EXISTS market_ingestions(
        id INTEGER PRIMARY KEY, source TEXT NOT NULL, kind TEXT NOT NULL,
        observed_date TEXT NOT NULL, fetched_at TEXT NOT NULL)""")
    conn.execute("INSERT INTO market_ingestions(source,kind,observed_date,fetched_at) VALUES(?,?,?,?)",
                 (source, kind, pd.Timestamp(observed).date().isoformat(), pd.Timestamp.now(tz="UTC").isoformat()))


if __name__ == "__main__":
    main()
