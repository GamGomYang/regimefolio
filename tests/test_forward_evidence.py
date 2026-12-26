import json
import sqlite3

import pandas as pd
import pytest

from forward_shadow import advance, policy
from market_evidence import archive, as_of, capture, verify
from safety import utc
from test_live_blackbox import seed_market
import live_core
import vintages


def test_partial_batch_and_fred_fallback(tmp_path, monkeypatch, capsys):
    import io
    import sys
    import market_evidence
    import observe_market
    db = tmp_path / "batch.db"
    def response(request, **kwargs):
        if "/data/T5YIE" in request.full_url:
            return io.BytesIO(b'<td>T5YIE</td><table id="data-table-observations"><tbody>'
                              b'<tr><th>2026-12-22</th><td>2.16</td></tr></tbody></table>'
                              b'<div id="extra-rows">#2026-12-23| . #2026-12-24| 2.16</div>')
        raise TimeoutError()
    monkeypatch.setattr(market_evidence, "urlopen", response)
    monkeypatch.setattr(sys, "argv", ["observe_market", "collect", "--db", str(db), "--source", "fred"])
    observe_market.main()
    assert json.loads(capsys.readouterr().out)[0]["csv_error"] == "TimeoutError"
    with archive(db) as conn:
        assert verify(conn)["edition"] == 2
        assert conn.execute("SELECT count(*) FROM collection_failure").fetchone()[0] == 1
        calls = []
        def collect(conn, source, symbol, version):
            calls.append(symbol)
            if symbol == "SPY":
                raise TimeoutError()
            return "ok"
        monkeypatch.setattr(observe_market, "collect", collect)
        result = observe_market.collect_batch(conn, "yahoo", ["SPY", "XLE"])
        assert calls == ["SPY", "XLE"] and result[1]["sha256"] == "ok"


def test_content_receipts_and_revisions(tmp_path):
    db = tmp_path / "archive.db"
    conn = archive(db,create=True)
    at = utc("2025-03-31T21:00Z")
    def save(value, seconds):
        now = at + pd.Timedelta(seconds=seconds)
        raw = f"observation_date,T5YIE\n2025-03-31,{value}\n".encode()
        capture(conn,"fred","SPY","fixture",raw,now,now,clock=lambda:now)
    for n,v in enumerate([2.,2.,3.,2.]):
        save(v,n)
        assert as_of(conn,"fred",at+pd.Timedelta(seconds=n)).value.tolist() == [v]
    assert verify(conn) == {"payload":2,"edition":2,"receipt":4}
    db = tmp_path / "strict.db"
    seed_market(db)
    with sqlite3.connect(db) as strict:
        live_core.initialize(strict)
        live_core.freeze_signals(strict,now=at)
        first = strict.execute("SELECT * FROM live_signal_snapshots").fetchall()
        counts = strict.execute("SELECT count(*) FROM market_vintages").fetchone()
        for kind,table in [('adjusted_close','prices'),('fred','fred_series')]:
            rows = strict.execute(f"SELECT * FROM {table} WHERE date='2025-03-31'")
            pub = live_core.nyse_calendar().session_close("2025-03-31")
            vintages.record(strict,kind,rows,pub,at)
        live_core.freeze_signals(strict,now=at)
        assert counts == strict.execute("SELECT count(*) FROM market_vintages").fetchone()
        assert first == strict.execute("SELECT * FROM live_signal_snapshots").fetchall()
        assert not strict.execute("SELECT 1 FROM signal_revisions").fetchone()


@pytest.mark.parametrize("mode",["RESEARCH","STRICT_SHADOW","FORWARD_SHADOW"])
@pytest.mark.parametrize("day,close_text,opening", [
    ("normal","2025-02-28T21:00Z","2025-03-03T14:30Z"),
    ("early","2024-11-29T18:00Z","2024-12-02T14:30Z"),
    ("dst","2025-03-07T21:00Z","2025-03-10T13:30Z"),
    ("holiday","2024-03-28T20:00Z","2024-04-01T13:30Z")])
@pytest.mark.parametrize("offset",[-1,0,899,900,901,1800,3600,3601,"before_open","after_open"])
def test_policy_boundaries(mode,day,close_text,opening,offset):
    close,op = utc(close_text),utc(opening)
    if isinstance(offset,str):
        now = op + pd.Timedelta(seconds=-1 if offset=="before_open" else 1)
    else:
        now = close + pd.Timedelta(seconds=offset)
    result = policy(mode,now=now,close=close,next_open=op,available=now,session_open=close-pd.Timedelta(hours=4),published=now,
                    confirmed=close-pd.Timedelta(days=1))
    if mode == "RESEARCH":
        assert result == (False,False,False)
    else:
        signal = offset in (900,901,1800,3600,3601,"before_open")
        if mode == "STRICT_SHADOW" and offset == "after_open":
            signal = True
        marks = (0,899,900) if mode=="STRICT_SHADOW" else (0,899,900,901,1800,3600)
        assert result == (signal,offset in marks,offset in marks)
    if mode=="STRICT_SHADOW":
        assert policy(mode,now=now,close=close,next_open=op,available=now,session_open=close-pd.Timedelta(hours=4)) == (False,False,False)


def test_publication_is_not_inferred(tmp_path):
    conn=archive(tmp_path/"archive",create=True)
    at=utc("2025-03-31T21:00Z")
    raw=b"ticker,date,closeadj,lastupdated\nSPY,2025-03-31,100,2025-04-01\n"
    capture(conn,"sharadar","SPY","fixture",raw,at,at,clock=lambda:at)
    row=as_of(conn,"sharadar",at).iloc[0]
    assert row.source_version=="2025-04-01"
    assert row.source_published_at is None and row.evidence_type=="OBSERVED_RESPONSE"
    conn.execute("UPDATE payload SET raw_payload=?", (raw+b"\n",))
    with pytest.raises(ValueError,match="PAYLOAD_HASH_MISMATCH"):
        verify(conn)


def test_forward_signal_and_fill_are_separate(tmp_path):
    conn=archive(tmp_path/"archive",create=True)
    cal=live_core.nyse_calendar()
    days=cal.sessions_in_range("2024-04-01","2025-04-01")
    from fetch_data import TICKERS
    def snapshot(d):
        at=cal.session_close(d)+pd.Timedelta(minutes=15)
        index=days[days<=d]
        frame=pd.DataFrame(100.,index=index,columns=TICKERS)
        raw=frame.rename_axis("Date").to_csv().encode()
        capture(conn,"mirror","SPY","fixture",raw,at,at,version=str(d),clock=lambda:at)
        rates=pd.Series(2.,index=index,name="T5YIE")
        raw=rates.rename_axis("observation_date").to_csv().encode()
        capture(conn,"fred","SPY","fixture",raw,at,at,clock=lambda:at)
        return at
    now=snapshot(pd.Timestamp("2025-03-31"))
    assert advance(conn,"mirror",clock=lambda:now)=="FORWARD_SIGNAL"
    assert advance(conn,"mirror",clock=lambda:now)=="NO_ACTION"
    assert conn.execute("SELECT count(*) FROM forward_nav").fetchone()[0]==0
    now=snapshot(pd.Timestamp("2025-04-01"))
    assert advance(conn,"mirror",clock=lambda:now)=="FORWARD_VALUATION"
    row=conn.execute("SELECT * FROM forward_nav").fetchone()
    assert row["equity"]==999 and json.loads(row["holdings"])=={"XLP":4.995,"IEF":4.995}
    assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='live_signal_snapshots'").fetchone()


def test_wrong_db_untouched_and_versions_survive(tmp_path):
    from market_evidence import archive
    other = tmp_path/"unrelated.db"
    with sqlite3.connect(other) as conn:
        conn.execute("CREATE TABLE marker(x)")
    before = other.read_bytes()
    with pytest.raises(ValueError,match="OBSERVATION_ARCHIVE_REQUIRED"):
        archive(other,create=True)
    assert other.read_bytes()==before
    conn = archive(tmp_path/"versions.db",create=True)
    raw=b"Date,SPY,XLE,XLK,XLU,XLP,IEF,XLI,XLF,XLB,XLV\n2025-01-31,1,1,1,1,1,1,1,1,1,1\n"
    a=utc("2025-02-01T12:00Z")
    b=a+pd.Timedelta(seconds=10)
    for version,now in [("v1",a),("v2",b)]:
        capture(conn,"mirror","SPY","fixture",raw,now,now,version=version,clock=lambda:now)
    assert verify(conn)=={"payload":1,"edition":20,"receipt":2}
    assert set(as_of(conn,"mirror",a).source_version)=={"v1"}
    assert set(as_of(conn,"mirror",b).source_version)=={"v2"}
    assert as_of(conn,"mirror",a-pd.Timedelta(seconds=1)).empty


def test_receipt_before_durable_storage_is_ineligible(tmp_path):
    conn=archive(tmp_path/"delayed",create=True)
    start=utc("2025-03-31T20:14:50Z")
    rx=start+pd.Timedelta(seconds=9)
    saved=start+pd.Timedelta(seconds=11)
    capture(conn,"fred","SPY","fixture",b"observation_date,T5YIE\n2025-03-31,2\n",
            start,rx,clock=lambda:saved)
    assert as_of(conn,"fred",rx).empty
    assert as_of(conn,"fred",saved).value.tolist()==[2.0]


def test_cli_observation_compare_report(tmp_path,monkeypatch,capsys):
    import io
    import sys
    import market_evidence as evidence
    import observe_market
    db=tmp_path/"cli.db"
    body=json.dumps({"chart":{"result":[{"meta":{"symbol":"SPY","currency":"USD"},
        "timestamp":[1743447600],"indicators":{"adjclose":[{"adjclose":[100.25]}]}}]}}).encode()
    monkeypatch.setattr(evidence,"urlopen",lambda *args,**kw:io.BytesIO(body))
    def cli(action,*extra):
        monkeypatch.setattr(sys,"argv",["observe_market",action,"--db",str(db),*extra])
        observe_market.main()
        return json.loads(capsys.readouterr().out)
    assert cli("collect","--source","yahoo","--symbol","SPY")
    assert cli("verify")=={"payload":1,"receipt":1,"edition":1}
    row,=cli("report","--day","2025-03-31")
    assert row["value"]==100.25 and row["source_published_at"] is None
    assert row["request_seconds"]>=0 and row["storage_seconds"]>=0
    edition,=cli("compare","--day","2025-03-31","--symbol","SPY")
    assert edition["source"]=="yahoo"


@pytest.mark.parametrize("offset,accepted",[(-1,False),(0,True),(899,True),(900,True),(901,False),(1800,False),(3600,False)])
def test_strict_actual_mark_on_early_close(offset,accepted):
    from safety import SafetyError
    day=pd.Timestamp("2024-11-29")
    class Calendar:
        def session_close(self,session):
            assert session==day
            return utc("2024-11-29T18:00Z")
    close=Calendar().session_close(day)
    received=close+pd.Timedelta(seconds=offset)
    with sqlite3.connect(":memory:") as conn:
        vintages.record(conn,"adjusted_close",[("2024-11-29","SPY",100)],received,received)
        if accepted:
            assert vintages.shadow_marks(conn,[day],Calendar(),["SPY"]).iloc[0,0]==100
        else:
            with pytest.raises(SafetyError,match="SHADOW_MARK_UNAVAILABLE"):
                vintages.shadow_marks(conn,[day],Calendar(),["SPY"])


def test_research_result_has_no_paper_fill_and_open_equality_is_blocked():
    close=utc("2024-03-28T20:00Z")
    opening=utc("2024-03-28T13:30Z")
    following=utc("2024-04-01T13:30Z")
    for mode in ("STRICT_SHADOW","FORWARD_SHADOW"):
        assert policy(mode,now=close,next_open=following,close=close,available=close,
                      published=close,session_open=opening,confirmed=opening)==(False,True,False)


def test_interruption_after_raw_commit_never_backdates_availability(tmp_path):
    conn = archive(tmp_path/"crash.db",create=True)
    at = utc("2025-03-31T21:00Z")
    raw = b"observation_date,T5YIE\n2025-03-31,2\n"
    def interrupted():
        raise RuntimeError("injected termination before receipt publication")
    with pytest.raises(RuntimeError,match="injected termination"):
        capture(conn,"fred","SPY","fixture",raw,at,at,clock=interrupted)
    assert verify(conn)["incomplete_receipts"] == 1
    assert as_of(conn,"fred",at).empty
    later = at + pd.Timedelta(hours=1)
    capture(conn,"fred","SPY","fixture",raw,later,later,clock=lambda:later)
    assert as_of(conn,"fred",at).empty
    assert as_of(conn,"fred",later).value.tolist()==[2]
