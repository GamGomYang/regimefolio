"""Public-response archive. No broker, operating database or scheduler dependency."""
import csv
from datetime import date
import hashlib
import io
import json
import math
import os
import re
from pathlib import Path
import sqlite3
from urllib.request import Request, urlopen

import pandas as pd
from fetch_data import TICKERS, fred_latest_edition
from safety import utc

APP_ID = 0x52464531
VERSION = "forward-evidence-2"
LIMIT = 16 * 1024 * 1024
PENDING = """CREATE TABLE IF NOT EXISTS pending_receipt(id INTEGER PRIMARY KEY,
 source TEXT NOT NULL,url TEXT NOT NULL,hash TEXT REFERENCES payload(hash),started TEXT NOT NULL,
 received TEXT NOT NULL,batch TEXT NOT NULL,symbol TEXT NOT NULL,version TEXT,collector TEXT NOT NULL)"""
SCHEMA = """
CREATE TABLE payload(hash TEXT PRIMARY KEY, raw_payload BLOB NOT NULL);
CREATE TABLE edition(id TEXT PRIMARY KEY, source TEXT NOT NULL,symbol TEXT NOT NULL,
 observation_date TEXT NOT NULL,value REAL NOT NULL,source_version TEXT,
 source_published_at TEXT,evidence_type TEXT NOT NULL);
CREATE TABLE member(batch TEXT NOT NULL, edition TEXT REFERENCES edition,
 PRIMARY KEY(batch,edition));
CREATE TABLE receipt(id INTEGER PRIMARY KEY,source TEXT NOT NULL,url TEXT NOT NULL,
 raw_payload_sha256 TEXT NOT NULL REFERENCES payload(hash),request_started_at TEXT NOT NULL,
 received_at TEXT NOT NULL,persisted_at TEXT NOT NULL,available_at TEXT NOT NULL,
 collector_version TEXT NOT NULL,batch TEXT NOT NULL,request_symbol TEXT NOT NULL,request_version TEXT);
CREATE INDEX receipt_cut ON receipt(source,available_at);
CREATE INDEX member_edition ON member(edition);
CREATE TABLE forward_signal(day TEXT PRIMARY KEY, confirmed TEXT NOT NULL, weights TEXT NOT NULL,
 price_source TEXT NOT NULL, inputs TEXT NOT NULL);
CREATE TABLE forward_nav(day TEXT PRIMARY KEY, recorded TEXT NOT NULL, equity REAL NOT NULL,
 holdings TEXT NOT NULL, source TEXT NOT NULL, inputs TEXT NOT NULL);
"""


def archive(path, *, create=False, readonly=False):
    path = Path(path)
    if create and readonly:
        raise ValueError("READONLY_ARCHIVE_CREATE")
    if path.is_symlink():
        raise ValueError("OBSERVATION_ARCHIVE_REQUIRED")
    new = False
    if create:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
            new = True
    conn = sqlite3.connect(path.resolve().as_uri() + ("?mode=ro" if readonly else "?mode=rw"), uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    if new:
        conn.executescript(f"BEGIN; PRAGMA application_id={APP_ID};" + SCHEMA + "COMMIT;")
    if conn.execute("PRAGMA application_id").fetchone()[0] != APP_ID:
        conn.close()
        raise ValueError("OBSERVATION_ARCHIVE_REQUIRED")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def stamp(value):
    return utc(value).isoformat(timespec="nanoseconds")


def fingerprint(value):
    return hashlib.sha256(value).hexdigest()


def parse(source, symbol, raw, version):
    if source == "fred" and version == "table":
        if not re.search(rb"<td>\s*T5YIE\s*</td>", raw):
            raise ValueError("FRED_SERIES_MISMATCH")
        table, = re.findall(rb'<table id="data-table-observations"[^>]*>.*?<tbody>(.*?)</tbody>', raw, re.S)
        rows = [re.findall(rb"<t[hd]\b[^>]*>\s*([^<]+?)\s*</t[hd]>", row)
                for row in re.findall(rb"<tr>(.*?)</tr>", table, re.S)]
        extra, = re.findall(rb'<div id="extra-rows">(.*?)</div>', raw, re.S)
        rows.extend(line.split(b"|") for line in extra.strip().split(b"#") if line)
        periods = re.findall(rb"<td>\s*(\d{4}-\d\d-\d\d) to (\d{4}-\d\d-\d\d)\s*</td>", raw)
        dates = [day.strip() for day, _ in rows]
        if not dates or dates != sorted(set(dates)) or (periods and periods != [(dates[0], dates[-1])]):
            raise ValueError("FRED_TABLE_RANGE_MISMATCH")
        for day, value in rows:
            day, value = day.strip(), value.strip()
            if value != b".":
                yield "T5YIE", day.decode("ascii"), value.decode("ascii"), None
        return
    if source == "fred-page":
        # A dataset update identifies the displayed edition, not an observation release time.
        visible = set(re.findall(rb'(\d{4}-\d{2}-\d{2}):\s*<span class="series-meta-observation-value">([-+\d.]+)</span>', raw))
        if len(visible) != 1:
            raise ValueError("FRED_EDITION_UNAVAILABLE")
        day, value = visible.pop()
        series = pd.Series([float(value)],index=pd.to_datetime([day.decode()]))
        day, value, updated = fred_latest_edition(raw,"T5YIE",series)
        yield "T5YIE",day,value,stamp(updated)
    elif source == "yahoo":
        result, = json.loads(raw)["chart"]["result"]
        if result["meta"]["symbol"] != symbol or result["meta"]["currency"] != "USD":
            raise ValueError("UNEXPECTED_INSTRUMENT")
        prices, = result["indicators"]["adjclose"]
        for key, value in zip(result["timestamp"], prices["adjclose"], strict=True):
            if value is not None:
                day = pd.Timestamp(key, unit="s", tz="UTC").tz_convert("America/New_York").date()
                yield symbol, str(day), value, None
    else:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
        for row in reader:
            if source == "fred":
                if row["T5YIE"] not in ("", "."):
                    yield "T5YIE", row["observation_date"], row["T5YIE"], None
            elif source == "sharadar":
                if row["ticker"] != symbol:
                    raise ValueError("UNEXPECTED_INSTRUMENT")
                yield symbol, row["date"], row["closeadj"], row["lastupdated"]
            elif source == "mirror":
                for ticker in TICKERS:
                    if row[ticker]:
                        yield ticker, row["Date"], row[ticker], version
            else:
                raise ValueError("UNKNOWN_SOURCE")


def capture(conn, source, symbol, url, raw, started, received, *, version=None, clock=utc):
    # First commit the bytes. A crash before the second commit leaves them ineligible.
    key = fingerprint(raw)
    batch = fingerprint(json.dumps((key,source,symbol,version,VERSION)).encode())
    start, end = stamp(started), stamp(received)
    if end < start:
        raise ValueError("CLOCK_REGRESSION")
    with conn:
        conn.execute("INSERT OR IGNORE INTO payload VALUES(?,?)", (key, raw))
        conn.execute(PENDING)
        event = conn.execute("INSERT INTO pending_receipt VALUES(NULL,?,?,?,?,?,?,?,?,?)",
                             (source,url,key,start,end,batch,symbol,version,VERSION)).lastrowid
    already_parsed = conn.execute("SELECT 1 FROM member WHERE batch=? LIMIT 1",(batch,)).fetchone()
    if not already_parsed:
        _store_editions(conn, source, symbol, raw, version, batch)
    with conn:
        saved = stamp(clock())
        if saved < end:
            raise ValueError("CLOCK_REGRESSION")
        conn.execute("INSERT INTO receipt VALUES(NULL,?,?,?,?,?,?,?,?,?,?,?)",
                     (source,url,key,start,end,saved,saved,VERSION,batch,symbol,version))
        conn.execute("DELETE FROM pending_receipt WHERE id=?",(event,))
    return key


def _store_editions(conn, source, symbol, raw, version, batch):
    with conn:
        rows = set()
        for ticker, day, value, provider_version in parse(source, symbol, raw, version):
            value = float(value)
            if (date.fromisoformat(day).isoformat() != day or not math.isfinite(value)
                    or (source not in ("fred","fred-page") and value <= 0) or (ticker, day) in rows):
                raise ValueError("INVALID_OBSERVATION")
            rows.add((ticker, day))
            fields = (source,ticker,day,value,provider_version,None,"OBSERVED_RESPONSE")
            edition = fingerprint(json.dumps(fields).encode())
            conn.execute("INSERT OR IGNORE INTO edition VALUES(?,?,?,?,?,?,?,?)", (edition,*fields))
            conn.execute("INSERT OR IGNORE INTO member VALUES(?,?)", (batch,edition))
        if not rows:
            raise ValueError("EMPTY_RESPONSE")


def collect(conn, source, symbol="SPY", version=None):
    if symbol not in TICKERS:
        raise ValueError("UNSUPPORTED_SYMBOL")
    urls = {"fred-page":"https://fred.stlouisfed.org/series/T5YIE", "fred":"https://fred.stlouisfed.org/graph/fredgraph.csv?id=T5YIE",
            "yahoo":f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=2y&interval=1d&events=div%2Csplits%2CcapitalGains",
            "sharadar":f"https://api.sharadar.com/v1.0/data/funds?api_key=test-api-key&ticker={symbol}&format=csv&fields=ticker,date,closeadj,lastupdated"}
    if source == "fred" and version == "table":
        url = "https://fred.stlouisfed.org/data/T5YIE.txt"
    elif source == "mirror":
        if not re.fullmatch("[0-9a-f]{40}", version or ""):
            raise ValueError("FULL_MIRROR_REVISION_REQUIRED")
        url = f"https://raw.githubusercontent.com/manisahni/marketdata/{version}/daily_adjclose.csv"
    else:
        url = urls[source]
    started = utc()
    with urlopen(Request(url, headers={"User-Agent":"Regimefolio-public-observer/1"}),timeout=20) as response:
        raw = response.read(LIMIT+1)
    received = utc()
    if len(raw) > LIMIT:
        raise ValueError("RESPONSE_TOO_LARGE")
    return capture(conn,source,symbol,url,raw,started,received,version=version)


def as_of(conn, source, cutoff):
    # Re-observation A -> B -> A must select A again, even when its edition ID is reused.
    return pd.read_sql("""WITH latest AS (
        SELECT id, row_number() OVER (PARTITION BY batch ORDER BY received_at DESC,id DESC) AS pos FROM receipt
        WHERE source=? AND available_at<=?
    ), ranked AS (
        SELECT e.*,r.id AS receipt_id,r.available_at,r.received_at,r.request_started_at,r.raw_payload_sha256,
        row_number() OVER (PARTITION BY symbol,observation_date ORDER BY r.received_at DESC,r.id DESC) AS n
        FROM latest l JOIN receipt r ON r.id=l.id JOIN member m ON m.batch=r.batch
        JOIN edition e ON e.id=m.edition AND e.source=r.source WHERE l.pos=1)
        SELECT * FROM ranked WHERE n=1 ORDER BY observation_date,symbol""",
        conn, params=(source,stamp(cutoff)))


def verify(conn):
    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or conn.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("INVALID_ARCHIVE")
    for key,raw in conn.execute("SELECT * FROM payload"):
        if fingerprint(raw) != key:
            raise ValueError("PAYLOAD_HASH_MISMATCH")
    for row in conn.execute("SELECT * FROM edition"):
        if fingerprint(json.dumps(tuple(row)[1:]).encode()) != row["id"]:
            raise ValueError("EDITION_HASH_MISMATCH")
    for row in conn.execute("SELECT * FROM receipt"):
        if not row["request_started_at"] <= row["received_at"] <= row["persisted_at"] <= row["available_at"]:
            raise ValueError("INVALID_RECEIPT_ORDER")
        if not conn.execute("SELECT 1 FROM member JOIN edition ON edition.id=member.edition WHERE batch=? AND source=?",
                            (row["batch"],row["source"])).fetchone():
            raise ValueError("EMPTY_RECEIPT")
        expected_batch = fingerprint(json.dumps((row["raw_payload_sha256"],row["source"],row["request_symbol"],
                                                 row["request_version"],row["collector_version"])).encode())
        if expected_batch != row["batch"]:
            raise ValueError("BATCH_HASH_MISMATCH")
    for row in conn.execute("SELECT r.*,p.raw_payload FROM receipt r JOIN payload p ON p.hash=r.raw_payload_sha256 GROUP BY batch"):
        expected = {fingerprint(json.dumps((row["source"],symbol,day,float(value),version,None,"OBSERVED_RESPONSE")).encode())
                    for symbol,day,value,version in parse(row["source"],row["request_symbol"],row["raw_payload"],row["request_version"])}
        recorded = {r[0] for r in conn.execute("SELECT edition FROM member WHERE batch=?",(row["batch"],))}
        if recorded != expected:
            raise ValueError("RECEIPT_CONTENT_MISMATCH")
    counts = {name:conn.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
              for name in ("payload","edition","receipt")}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='pending_receipt'").fetchone():
        pending = conn.execute("SELECT count(*) FROM pending_receipt").fetchone()[0]
        if pending:
            counts["incomplete_receipts"] = pending
    return counts
