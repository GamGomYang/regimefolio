from fractions import Fraction
import sqlite3

import pandas as pd
import pytest

from safety import SafetyError, utc
from test_execution_service import service, cash_evidence, planned, QUOTE
from test_execution_ledger import ledger, order, NOW


def test_t10_scan_changes_before_publish(service):
    original = service.client.orders
    scans = []
    def moving(status):
        scans.append(status)
        if status == "OPEN" and scans.count(status) > 1:
            return [order("in-flight")]
        return original(status)
    service.client.orders = moving
    with pytest.raises(SafetyError, match="INCONSISTENT_ORDER_SCAN"):
        service.reconcile(cash_evidence=cash_evidence())
    with service.ledger.transaction() as conn:
        assert not conn.execute("SELECT reconciled FROM broker_accounts").fetchone()[0]


@pytest.mark.parametrize("seconds", [599,600,601])
def test_t11_unknown_has_one_external_receipt(service, seconds):
    intent = planned(service)
    service.client.lose = True
    op = service.create(intent, QUOTE)
    service.client.lose = False
    later = utc(NOW) + pd.Timedelta(seconds=seconds)
    service.ledger.clock = lambda: later
    with service.ledger.transaction() as conn:
        conn.execute("UPDATE stream_state SET updated_at=?", (later.isoformat(),))
    assert service.recover(op) == "UNKNOWN"
    assert service.create(intent, QUOTE) == op
    assert service.client.calls == [("CREATE", intent)]


def test_t14_chain_historical_cash(ledger):
    t0 = utc(NOW)
    def tick(seconds):
        at = t0 + pd.Timedelta(seconds=seconds)
        ledger.clock = lambda: at
        return at
    ledger.observe("1",order("p",filled="1",status="REPLACED"))
    t1 = tick(1)
    ledger.bind("1","c",parent="p",semantics="CARRY_FORWARD",evidence="test")
    ledger.observe("1",order("c",filled="2",status="REPLACED"))
    t2 = tick(2)
    ledger.bind("1","g",parent="c",semantics="CARRY_FORWARD",evidence="test")
    ledger.observe("1",order("g",filled="4"))
    t3 = tick(3)
    ledger.confirm_settlement("1","g",confirmed_at=t3,source="fixture statement")
    t4 = tick(4)
    ledger.observe("1",order("p",filled="2",fee="1",status="REPLACED"))
    ledger.movement("1","fx",kind="FX",source="test",effective_at=t4,cash={"USD":"-2","KRW":"2000"})
    from reference.order_model import balance_at
    journal = [(t0,{"shares":1,"pending":-100}), (t1,{"shares":1,"pending":-100}),
               (t2,{"shares":2,"pending":-200}), (t3,{"pending":200,"USD":-200}),
               (t4,{"shares":1,"pending":-101,"USD":-2,"KRW":2000})]
    for at,_ in journal:
        expected = balance_at(journal, at)
        book = ledger.balances("1",as_of=at)
        assert Fraction(book["holdings"]["USD:XLK"]) == expected["shares"]
        assert Fraction(book["unsettled"]["USD"]) == expected["pending"]
        assert Fraction(book["settled"]["USD"]) == expected["USD"]
        assert Fraction(book["settled"]["KRW"]) == expected["KRW"]


def test_t26_failed_witness_write_never_sends(service):
    intent = planned(service)
    with sqlite3.connect(service.journal_path) as conn:
        conn.execute("CREATE TRIGGER refuse BEFORE INSERT ON entries BEGIN SELECT RAISE(ABORT,'simulated disk error'); END")
    op = service.create(intent,QUOTE)
    assert service.operation(op)["state"] == "ABORTED"
    assert not service.client.calls


def test_t26_child_denies_external_resolution():
    import subprocess
    import sys
    # An audit event exercises the resolver boundary without transmitting a packet on RED.
    probe = "import sys; sys.audit('socket.getaddrinfo','offline.invalid',443,0,0,0)"
    child = subprocess.run([sys.executable,"-c",probe],capture_output=True,text=True)
    assert child.returncode != 0 and "OFFLINE_NETWORK_DENIED" in child.stderr


def test_t26_backup_failure_preserves_good_publication(tmp_path):
    from broker.witness import publish_backup
    destination = tmp_path/"backup.db"
    with sqlite3.connect(":memory:") as conn:
        conn.execute("CREATE TABLE marker(x)")
        publish_backup(conn,destination)
    before = destination.read_bytes()
    class Interrupted:
        def backup(self,target):
            target.execute("CREATE TABLE partial(x)")
            raise sqlite3.OperationalError("injected interruption")
    with pytest.raises(sqlite3.OperationalError):
        publish_backup(Interrupted(),destination,replace=True)
    damaged = tmp_path/"damaged.db"
    damaged.write_bytes(b"damaged source file")
    with sqlite3.connect(damaged) as bad, pytest.raises(sqlite3.DatabaseError):
        publish_backup(bad,destination,replace=True)
    assert destination.read_bytes() == before


def test_t26_native_child_network_isolation(tmp_path):
    import sys
    from scripts.offline_child import run
    # A loopback listener is an observable canary, no packet leaves the machine.
    import socket
    with socket.socket() as canary:
        canary.bind(("127.0.0.1",0))
        canary.listen()
        port=canary.getsockname()[1]
        program = ("import socket; s=socket.socket(); s.settimeout(1); "
                   f"print(s.connect_ex(('127.0.0.1',{port})))")
        child = run([sys.executable,"-I","-c",program],isolated_dir=tmp_path)
        assert child.returncode == 0, child.stderr
        assert int(child.stdout) != 0


def test_t10_known_order_omitted_in_both_passes(service):
    service.ingest(order("external",status="CANCELED"))
    with pytest.raises(SafetyError,match="INCOMPLETE_ORDER_SCAN"):
        service.reconcile(cash_evidence=cash_evidence())
    with service.ledger.transaction() as conn:
        assert not conn.execute("SELECT reconciled FROM broker_accounts").fetchone()[0]


def test_t26_child_denies_protected_files_and_secrets(tmp_path, monkeypatch):
    import sys
    from scripts.offline_child import run
    secret = "FAKE_TEST_ONLY_CANARY"
    monkeypatch.setenv("MARKET_TEST_CANARY",secret)
    protected = tmp_path/"operating-data"
    protected.mkdir()
    fixture = protected/"account"
    fixture.write_text(secret)
    program = ("import os,sys; assert 'MARKET_TEST_CANARY' not in os.environ; "
               "open(sys.argv[1]).read()")
    child = run([sys.executable,"-I","-c",program,str(fixture)],
                isolated_dir=tmp_path,protected_dir=protected)
    assert child.returncode != 0 and "PermissionError" in child.stderr
    assert secret not in child.stderr + child.stdout
