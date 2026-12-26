import json
import threading

import pytest

import execution_cli
from broker.ledger import Ledger
from broker.stream import OrderStream
from broker.transactions import collect
from safety import SafetyError, utc
from test_execution_service import FakeToss, service, cash_evidence, QUOTE
from test_order_stream import ws_server, state, wait_for
from test_toss_client import Responses


def test_cli_stream_reconciles_with_its_own_lease(tmp_path, monkeypatch):
    path = tmp_path / "exec.db"
    file = tmp_path / "cash.json"
    cash = cash_evidence()
    file.write_text(json.dumps(dict(cash, holdings={}, unsettled=[], cutover=cash["observed_at"])))
    args = ["--db", str(path), "--account", "1"]
    assert execution_cli.main(["init", *args, "--file", str(file)]) == 0
    client = FakeToss()
    client._auth = lambda: "FAKE_ONLY"
    monkeypatch.setattr(execution_cli, "TossClient", lambda **kw: client)
    ledger = Ledger(path)
    with ws_server() as (connector, *_):
        class LocalStream(OrderStream):
            def run(self, stop):
                self.connector = connector
                thread = threading.Thread(target=self.session, args=(stop,), daemon=True)
                thread.start()
                try:
                    wait_for(lambda: state(ledger) == "READY")
                finally:
                    stop.set()
                    thread.join(timeout=4)
        monkeypatch.setattr(execution_cli, "OrderStream", LocalStream)
        file.write_text(json.dumps(dict(cash, observed_at=utc().isoformat())))
        assert execution_cli.main(["stream", *args, "--cash-file", str(file)]) == 0
    assert client.calls == []


def test_portfolio_prices_required_and_sealed(service):
    with service.ledger.transaction() as conn:
        conn.execute("UPDATE live_signal_snapshots SET target_weights=?", ('{"XLP":0.5,"IEF":0.5}',))
    intent = service.engine.plan("1", "2025-03-31", "XLP", "BUY", 2, 100)
    quote = dict(QUOTE, symbol="XLP")
    with pytest.raises(SafetyError, match="INCOMPLETE_PORTFOLIO_PRICES"):
        service.create(intent, quote)
    with pytest.raises(SafetyError, match="STALE_OR_FUTURE_DATA"):
        service.create(intent, dict(quote, portfolio=[dict(QUOTE, symbol="IEF", timestamp="2025-03-31T21:00Z")]))
    assert not service.client.calls
    op = service.create(intent, dict(quote, portfolio=[dict(QUOTE, symbol="IEF")]))
    assert service.operation(op)["state"] == "ACKNOWLEDGED"


def test_transaction_pages_are_account_scoped():
    fake = Responses({"transactions": [], "hasNext": True, "nextCursor": "a+b"},
                     {"transactions": [], "hasNext": False})
    assert collect(fake.client().transactions_page) == ()
    method, path, headers, _ = fake.calls[-1]
    assert method == "GET" and path == "/api/v1/transactions?limit=100&cursor=a%2Bb"
    assert headers["X-Tossinvest-Account"] == "1"


def test_saved_balance_and_two_asset_rehearsal(tmp_path):
    from broker.read_model import sync
    from broker.rehearsal import compare
    from test_read_model import ReadBroker

    db = tmp_path / "read.db"
    client = ReadBroker()
    records = []
    for second in ("00", "01"):
        at = "2025-04-01T15:00:" + second + "Z"
        sync(client, db, now=at)
        book = dict(holdings={}, settled={"USD": "1050", "KRW": "0"},
                    unsettled={"USD": "0", "KRW": "0"}, as_of=at, account="1")
        records.append(dict(account="1", observed_at=at,
                            ledger=dict(book, complete=True, source="ledger"),
                            statement=dict(book, source="statement")))
    records[-1]["plan"] = dict(signal_date="2025-03-31", confirmed_at="2025-03-31T21:00Z",
                               weights={"XLP": "0.5", "IEF": "0.5"}, nav="1050",
                               fee_buffer="0.005", limits={"XLP": "100", "IEF": "100"})
    result = compare(db, records)
    assert result["submitted"] is False
    assert [(r["symbol"], r["quantity"]) for r in result["observations"][-1]["paper_orders"]] == [
        ("IEF", "5"), ("XLP", "5")]
    records[-1]["plan"]["limits"]["XLP"] = "110"
    with pytest.raises(SafetyError, match="INSUFFICIENT_SETTLED_CASH"):
        compare(db, records)
    records[-1]["statement"]["settled"] = {"USD": "1049", "KRW": "0"}
    with pytest.raises(SafetyError, match="BALANCE_MISMATCH"):
        compare(db, records)


def test_readiness_without_receipts(tmp_path):
    from datetime import date
    from market_evidence import archive
    from observe_market import readiness

    with archive(tmp_path / "empty.db", create=True) as conn:
        report = readiness(conn, date(2025, 3, 31), now="2025-04-01T14:00Z")
        assert len(report["missing"]) == 10
        assert "SIGNAL_MISSED" in report["issues"]
        assert "FRED_HISTORY_PENDING" in report["issues"]


def test_rotation_requires_selling_before_buying():
    from broker.target_guard import rebalance
    from test_target_guard import cut

    plan = cut(weights={"XLP": "1"}, limits={"XLK": "100", "XLP": "100"}, sellable={"XLK": "1"})
    assert rebalance(plan) == [dict(symbol="XLK", side="SELL", quantity="1", limit="100")]


def test_independent_anchor_rejects_joint_rollback(service, tmp_path):
    import shutil
    from broker.execution import TradingService
    from broker.witness import anchor
    from test_execution_service import planned

    intent = planned(service)
    db = tmp_path / "old.db"
    journal = tmp_path / "old.dispatch.db"
    execution_cli.backup(service.engine.path, db)
    shutil.copyfile(service.journal_path, journal)
    service.create(intent, QUOTE)
    with service.ledger.transaction() as conn:
        pinned = anchor(conn, "1")
    restored = TradingService(db, service.client, offline=True, clock=service.ledger.clock)
    with pytest.raises(SafetyError, match="JOURNAL_ANCHOR_MISMATCH"):
        restored.restore_epoch(journal, expected_anchor=pinned)
    with restored.ledger.transaction() as conn:
        assert conn.execute("SELECT quarantine FROM recovery_epoch").fetchone()[0] == 1
    assert len(service.client.calls) == 1


def test_truncated_fred_table_rejected():
    from market_evidence import parse
    raw = (b'<td>T5YIE</td><td>2026-12-22 to 2026-12-24</td>'
           b'<table id="data-table-observations"><tbody>'
           b'<tr><th>2026-12-22</th><td>2.16</td></tr></tbody></table>'
           b'<div id="extra-rows">#2026-12-23| 2.18</div>')
    with pytest.raises(ValueError, match="FRED_TABLE_RANGE_MISMATCH"):
        list(parse("fred", "SPY", raw, "table"))


def test_late_price_cannot_satisfy_mark_cutoff(tmp_path):
    from datetime import date
    from market_evidence import archive, capture
    from observe_market import readiness

    at = utc("2025-03-31T21:01Z")
    body = {"meta": {"symbol": "SPY", "currency": "USD"},
            "timestamp": [1743447600], "indicators": {"adjclose": [{"adjclose": [100]}]}}
    with archive(tmp_path / "late.db", create=True) as conn:
        capture(conn, "yahoo", "SPY", "fixture", json.dumps({"chart": {"result": [body]}}).encode(),
                at, at, clock=lambda: at)
        report = readiness(conn, date(2025, 3, 31), now=at)
        assert "SPY" not in report["missing"]
        assert "SPY" in report["missing_at_mark_cutoff"]
