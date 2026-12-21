"""Validate a Yahoo adjusted-price basis change using archived response evidence."""
import json
import math

import pandas as pd

from safety import SafetyError


def _day(timestamp):
    return str(pd.Timestamp(timestamp, unit="s", tz="UTC").tz_convert("America/New_York").date())


def _response(conn, receipt, symbol):
    row = conn.execute("""SELECT p.raw_payload FROM receipt r JOIN payload p ON p.hash=r.raw_payload_sha256
        WHERE r.id=? AND r.source='yahoo' AND r.request_symbol=?""", (receipt, symbol)).fetchone()
    if not row:
        raise ValueError("missing Yahoo receipt")
    result, = json.loads(row[0])["chart"]["result"]
    if result["meta"]["symbol"] != symbol or result["meta"]["currency"] != "USD":
        raise ValueError("instrument mismatch")
    return result


def _closes(result):
    quote, = result["indicators"]["quote"]
    adjusted, = result["indicators"]["adjclose"]
    marks = {}
    for ts, raw, adj in zip(result["timestamp"], quote["close"], adjusted["adjclose"], strict=True):
        day = _day(ts)
        if day in marks:
            raise ValueError("duplicate observation")
        marks[day] = (raw, adj)
    return marks


def _positive(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError("invalid action data")
    return float(value)


def _matches(actual, expected):
    # Vendor historical bars use rounded floating point numbers.
    return math.isclose(_positive(actual), _positive(expected), rel_tol=1e-6, abs_tol=1e-5)


def rebase(conn, symbol, previous_day, day, old_receipt, receipt, old_adjusted, new_previous_adjusted, new_mark, quantity):
    """Apply an evidenced change to synthetic adjusted-price units, atomically with NAV."""
    try:
        old = _response(conn, old_receipt, symbol)
        new = _response(conn, receipt, symbol)
        old_marks, new_marks = _closes(old), _closes(new)
        if max(old_marks) != previous_day or max(new_marks) != day:
            raise ValueError("not a terminal daily bar")
        old_close, old_adj = old_marks[previous_day]
        new_close, new_adj = new_marks[previous_day]
        today_close, today_adj = new_marks[day]
        if not all((_matches(old_adj, old_adjusted), _matches(old_close, old_adj),
                    _matches(new_adj, new_previous_adjusted), _matches(today_adj, new_mark),
                    _matches(today_close, today_adj))):
            raise ValueError("incompatible terminal marks")
        actions = []
        split, dividend = 1., 0.
        for kind, records in new.get("events", {}).items():
            for key, event in records.items():
                event_day = _day(event["date"])
                if event_day != day:
                    continue
                if key != str(event["date"]) or kind not in ("splits", "dividends"):
                    raise ValueError("unsupported event")
                if any(a["kind"] == kind for a in actions):
                    raise ValueError("duplicate event")
                if kind == "splits":
                    split = _positive(event["numerator"]) / _positive(event["denominator"])
                else:
                    dividend = _positive(event["amount"])
                actions.append({"kind": kind, "event": event})
        if not actions or dividend >= _positive(new_close):
            raise ValueError("missing or invalid adjustment")
        expected_close = _positive(old_close) / split
        if not _matches(new_close, expected_close) or not _matches(new_adj, expected_close - dividend):
            raise ValueError("action does not explain revised mark")
        factor = _positive(old_adjusted) / _positive(new_previous_adjusted)
        new_quantity = quantity * factor
        if not math.isfinite(new_quantity) or new_quantity <= 0:
            raise ValueError("invalid rebased units")
    except (ValueError, TypeError, KeyError, IndexError, ArithmeticError, AttributeError) as exc:
        raise SafetyError("FORWARD_ADJUSTMENT_REVIEW_REQUIRED") from exc

    conn.execute("""CREATE TABLE IF NOT EXISTS forward_adjustment(
        day TEXT NOT NULL,symbol TEXT NOT NULL,previous_day TEXT NOT NULL,
        old_receipt INTEGER NOT NULL REFERENCES receipt(id),receipt INTEGER NOT NULL REFERENCES receipt(id),
        old_adjusted REAL NOT NULL,new_previous_adjusted REAL NOT NULL,
        old_units REAL NOT NULL,new_units REAL NOT NULL,events TEXT NOT NULL,
        PRIMARY KEY(day,symbol))""")
    conn.execute("INSERT INTO forward_adjustment VALUES(?,?,?,?,?,?,?,?,?,?)",
                 (day,symbol,previous_day,old_receipt,receipt,old_adjusted,new_previous_adjusted,
                  quantity,new_quantity,json.dumps(actions,sort_keys=True)))
    return new_quantity
