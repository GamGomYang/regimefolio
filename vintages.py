"""Append-only observation history. Source publication and local receipt are distinct."""
import hashlib
import json
import pandas as pd
from safety import AvailabilityError, SafetyError, utc


def record(conn, kind, rows, published_at=None, received_at=None):
    conn.execute("""CREATE TABLE IF NOT EXISTS market_vintages(
        kind TEXT NOT NULL, day TEXT NOT NULL, symbol TEXT NOT NULL,
        value REAL NOT NULL, published_ns INTEGER, received_ns INTEGER NOT NULL,
        digest TEXT PRIMARY KEY)""")
    conn.execute('CREATE INDEX IF NOT EXISTS market_edition_history ON market_vintages(kind,day,symbol,published_ns,received_ns DESC)')
    received = utc(received_at).value
    published = None if published_at is None else utc(published_at).value
    if published is not None and published > received:
        raise SafetyError('INVALID_PUBLICATION_ORDER')
    def observations():
        for day,symbol,value in rows:
            data = (kind,day,symbol,float(value),published,received)
            yield (*data,hashlib.sha256(json.dumps(data).encode()).hexdigest())
    # The first receipt identifies an unchanged edition; never shift its as-of boundary.
    for data in observations():
        kind,day,symbol,value,pub,rx,_ = data
        prior = conn.execute("""SELECT value,received_ns FROM market_vintages WHERE kind=? AND day=?
            AND symbol=? AND published_ns IS ? AND received_ns<=?
            ORDER BY received_ns DESC LIMIT 1""",(kind,day,symbol,pub,rx)).fetchone()
        if prior and prior[0] == value:
            continue
        conn.execute("INSERT OR IGNORE INTO market_vintages VALUES(?,?,?,?,?,?,?)",data)


def history(conn, as_of):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='market_vintages'").fetchone():
        raise SafetyError('SOURCE_AVAILABILITY_REQUIRED')
    cutoff = utc(as_of)
    rows = pd.read_sql("""WITH ranked AS (
        SELECT *,dense_rank() OVER (PARTITION BY kind,day,symbol
          ORDER BY published_ns DESC,received_ns DESC) AS priority
        FROM market_vintages WHERE received_ns<=? AND published_ns<=? AND day<=?)
        SELECT kind,day,symbol,value,digest FROM ranked WHERE priority=1
        ORDER BY day,kind,symbol""",conn,params=(cutoff.value,cutoff.value,
        cutoff.tz_convert('America/New_York').date().isoformat()),parse_dates=['day'])
    if rows.empty:
        raise SafetyError('SOURCE_AVAILABILITY_REQUIRED')
    if rows.duplicated(['kind','day','symbol']).any():
        raise SafetyError('SOURCE_AVAILABILITY_AMBIGUOUS')
    prices = rows[rows.kind=='adjusted_close'].pivot(index='day',columns='symbol',values='value')
    fred = rows[(rows.kind=='fred') & (rows.symbol=='T5YIE')].set_index('day').value
    if prices.empty or fred.empty:
        raise SafetyError('SOURCE_AVAILABILITY_REQUIRED')
    prices.index.name='date'
    return prices,fred.reindex(prices.index,method='ffill'),rows


def shadow_marks(conn, dates, calendar, symbols):
    """Model the close using only editions available by that session's data cut."""
    cutoffs = {day: (calendar.session_close(day)+pd.Timedelta(minutes=15)).value for day in dates}
    rows = pd.read_sql("""SELECT day,symbol,value,published_ns,received_ns FROM market_vintages
        WHERE kind='adjusted_close' AND day>=? AND published_ns IS NOT NULL""",
        conn,params=(dates[0].date().isoformat(),),parse_dates=['day'])
    closes = rows.day.map(cutoffs) - pd.Timedelta(minutes=15).value
    rows = rows[(rows.received_ns >= closes) & (rows.received_ns <= rows.day.map(cutoffs))]
    rows = rows.sort_values(['published_ns','received_ns'])
    if rows.duplicated(['day','symbol','published_ns','received_ns']).any():
        raise SafetyError('AMBIGUOUS_SHADOW_MARK')
    marks = rows.drop_duplicates(['day','symbol'],keep='last').pivot(index='day',columns='symbol',values='value')
    marks = marks.reindex(index=dates,columns=symbols)
    invalid = (marks.isna() | (marks <= 0)).stack()
    if invalid.any():
        day, symbol = invalid[invalid].index[0]
        deadline = pd.Timestamp(cutoffs[day], tz='UTC')
        raise AvailabilityError('SHADOW_MARK_UNAVAILABLE', f'{symbol} on {day.date()}, receipt cutoff {deadline}')
    return marks
