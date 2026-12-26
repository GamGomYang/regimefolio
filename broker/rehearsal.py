"""Offline comparison of stored read snapshots, independent statements and ledger exports."""
from contextlib import closing
from decimal import Decimal
import json
from pathlib import Path
import sqlite3

from broker.ledger import Ledger
from broker.target_guard import rebalance
from live_core import TRADE_TICKERS, nyse_calendar
from safety import SafetyError, fresh, utc


def balances(record):
    cash = {}
    for key in ("settled", "unsettled"):
        values = Ledger._cash(record[key])
        if set(values) != {"KRW", "USD"}:
            raise SafetyError("INCOMPLETE_BALANCE")
        cash[key] = {k: Decimal(v) for k, v in values.items()}
    cash["holdings"] = {k: Decimal(v) for k, v in Ledger._holdings(record["holdings"]).items()}
    return cash


def shadow(snapshot, book, evidence, at):
    calendar = nyse_calendar()
    day = at.tz_convert("America/New_York").date()
    signal = evidence["signal_date"]
    if (not calendar.is_session(day) or not calendar.session_open(day) <= at < calendar.session_close(day)
            or calendar.previous_session(day).date().isoformat() != signal
            or calendar.next_session(signal).month == calendar.date_to_session(signal).month
            or not calendar.session_close(signal) <= utc(evidence["confirmed_at"]) < calendar.session_open(day)):
        raise SafetyError("INELIGIBLE_SIGNAL_SESSION")
    if snapshot["open_orders"]:
        raise SafetyError("OPEN_ORDERS_REQUIRE_REVIEW")
    if any(book[k]["KRW"] for k in ("settled", "unsettled")):
        raise SafetyError("FX_VALUATION_REQUIRED")
    if any(not key.startswith("USD:") for key in book["holdings"]):
        raise SafetyError("UNSUPPORTED_HOLDING")
    held = {k[4:]: str(v) for k, v in book["holdings"].items()}
    active = set(held) | set(evidence["weights"])
    if not active or not active <= set(TRADE_TICKERS):
        raise SafetyError("UNVERIFIED_TARGET")
    prices = {}
    for row in snapshot["prices"]:
        symbol = row["symbol"]
        if symbol in prices or row["currency"] != "USD":
            raise SafetyError("QUOTE_MISMATCH")
        fresh(row["timestamp"], at, 30)
        prices[symbol] = row["lastPrice"]
    if not active <= prices.keys():
        raise SafetyError("INCOMPLETE_PORTFOLIO_PRICES")
    cut = dict(active=active, weights=evidence["weights"], limits=evidence["limits"],
               fee_buffer=evidence["fee_buffer"], prices=prices, holdings=held,
               nav=evidence["nav"], buying_power=snapshot["buying_power"],
               sellable=snapshot["sellable"], open_orders=[], checked_at=at, snapshot_at=at,
               now=at, settled_usd=str(book["settled"]["USD"]),
               unsettled_usd=str(book["unsettled"]["USD"]))
    return rebalance(cut)


def compare(path, records):
    if len(records) < 2:
        raise SafetyError("TWO_OBSERVATIONS_REQUIRED")
    account = records[0]["account"]
    previous = None
    results = []
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        if conn.execute("SELECT 1 FROM read_issues WHERE account=?", (account,)).fetchone():
            raise SafetyError("BROKER_REVIEW_REQUIRED")
        for record in records:
            at = utc(record["observed_at"])
            if record["account"] != account or (previous is not None and at <= previous):
                raise SafetyError("INVALID_OBSERVATION_SEQUENCE")
            previous = at
            row = conn.execute("SELECT payload FROM observations WHERE account=? AND observed_at=?",
                               (account, at.isoformat())).fetchone()
            if not row:
                raise SafetyError("ACCOUNT_SNAPSHOT_REQUIRED")
            snapshot = json.loads(row[0])
            statement, ledger = record["statement"], record["ledger"]
            for item in (statement, ledger):
                if item["account"] != account or not item["source"] or utc(item["as_of"]) != at:
                    raise SafetyError("EVIDENCE_SCOPE_MISMATCH")
            if statement["source"] == ledger["source"] or ledger["complete"] is not True:
                raise SafetyError("INCOMPLETE_EVIDENCE")
            book = balances(ledger)
            holdings = {r["currency"] + ":" + r["symbol"]: r["quantity"] for r in snapshot["holdings"]}
            if len(holdings) != len(snapshot["holdings"]):
                raise SafetyError("DUPLICATE_HOLDINGS")
            observed = {k: Decimal(v) for k, v in Ledger._holdings(holdings).items()}
            if book != balances(statement) or observed != book["holdings"]:
                raise SafetyError("BALANCE_MISMATCH")
            result = {"observed_at": at.isoformat(), "balances": "MATCH"}
            if "plan" in record:
                result["paper_orders"] = shadow(snapshot, book, record["plan"], at)
            results.append(result)
    return {"mode": "OFFLINE_COMPARISON", "submitted": False, "observations": results}
