import json
from decimal import Decimal
from fractions import Fraction as Q
from dataclasses import replace
import pytest
from safety import SafetyError
from broker.ledger import Ledger
from broker.execution import TradingService
from execution_cli import backup
from test_execution_service import service,accepted,planned,QUOTE,cash_evidence
from test_execution_ledger import ledger,order,NOW,CUTOVER


def test_t13_fixed_cut(ledger):
    ledger.observe('1',order('p',filled='2',status='REPLACED'))
    ledger.bind('1','c',parent='p',semantics='CARRY_FORWARD',evidence='fixture')
    ledger.observe('1',order('c',filled='5'))
    for q in ('2','3'):
        ledger.observe('1',order('p',filled=q,fee='1',status='REPLACED'))
        book=ledger.balances('1')
        assert Q(book['unsettled']['USD']) == -(int(q)+3)*100-1
        assert Q(book['holdings']['USD:XLK'])==int(q)+3
        assert not book['complete']
    ledger.rebuild_projection('1')
    assert ledger.balances('1')==book
    with ledger.transaction() as conn:
        assert conn.execute("SELECT count(*) FROM ledger_issues WHERE code='PARENT_CUT_CHANGED'").fetchone()[0]


def test_t22_unprivileged_admin(tmp_path):
    book=Ledger(tmp_path/'local.db',clock=lambda:NOW)
    book.bootstrap('1',holdings={},settled={'USD':'0','KRW':'0'},unsettled=[],cutover=CUTOVER,source='fixture')
    with pytest.raises(SafetyError,match='ADMIN'):
        book.movement('1','m',kind='DEPOSIT',effective_at=NOW,source='fixture',cash={'USD':'10'})


def test_t24_old_backup(service,tmp_path):
    intent=planned(service)
    path=tmp_path/'restore.db'
    backup(service.engine.path,path)
    service.client.lose=True
    op=service.create(intent,QUOTE)
    assert service.operation(op)['state']=='UNKNOWN'
    restored=TradingService(path,service.client,offline=True,clock=service.ledger.clock,market_guard=lambda:True)
    with restored.ledger.transaction() as c:
        c.execute("UPDATE stream_state SET state='READY',generation='new'")
        c.execute("UPDATE ledger_accounts SET checked_generation=generation")
    restored.ledger.owner.set('new')
    with pytest.raises(SafetyError,match='RESTORE'):
        restored.enable()
    with pytest.raises(SafetyError,match='JOURNAL'):
        restored.restore_epoch(service.journal_path)
    assert len(service.client.calls)==1


def test_t19_daily_history(service):
    intent,_=accepted(service)
    service.engine.limits=replace(service.engine.limits,daily_usd=Decimal('550'))
    op=service.modify(intent,101,QUOTE)
    service.recover(op)
    assert service.reconcile(cash_evidence=cash_evidence())
    with pytest.raises(SafetyError,match='DAILY_LIMIT'):
        service.modify(intent,102,QUOTE)
    assert len(service.client.calls)==2


def test_t19_partial_limit(service):
    intent,_=accepted(service)
    key=service.engine.get(intent)['broker_id']
    service.client.rows[key]=order(key,quantity='2',filled='1',fee='3')
    service.client.holdings=lambda:{'items':[dict(currency='USD',symbol='XLK',quantity='1')]}
    cash=cash_evidence()
    cash['unsettled']['USD']='-103'
    cash['nav']='9997'
    assert service.reconcile(cash_evidence=cash)
    service.engine.limits=replace(service.engine.limits,order_usd=Decimal('203'))
    with pytest.raises(SafetyError,match='ORDER_LIMIT'):
        service.modify(intent,101,QUOTE)
    assert len(service.client.calls)==1


def test_t19_late_fill(service):
    intent,_=accepted(service)
    key=service.engine.get(intent)['broker_id']
    send=service._transmit
    def race(op):
        service.ingest(order(key,quantity='2',filled='1'))
        send(op)
    service._transmit=race
    op=service.modify(intent,101,QUOTE)
    assert service.operation(op)['state']=='ABORTED'
    assert len(service.client.calls)==1


@pytest.mark.parametrize('path',[
    ('ACK','PARTIAL','CANCEL','CANCELLED'), ('ACK','PARTIAL','DONE'), ('ACK','REJECT'),
    ('LOSS','LOSS'), ('ACK','REPLACE','DONE')])
def test_t13_transitions(service,path):
    from reference.order_model import step
    intent=planned(service)
    state='NEW'
    quantity=0
    for action in path:
        if action in ('ACK','LOSS'):
            service.client.lose=action=='LOSS'
            op=service.create(intent,QUOTE)
            if action=='ACK':
                service.recover(op)
                assert service.reconcile(cash_evidence=cash_evidence())
        elif action=='REPLACE':
            service.recover(service.modify(intent,100,QUOTE))
        else:
            status={'PARTIAL':'PARTIAL_FILLED','DONE':'FILLED','REJECT':'REJECTED',
                    'CANCEL':'PENDING_CANCEL','CANCELLED':'CANCELED'}[action]
            quantity={'PARTIAL':1,'DONE':2,'CANCELLED':2}.get(action,quantity)
            key=service.engine.get(intent)['broker_id']
            service.ingest(order(key,quantity='2',filled=str(quantity),status=status,
                                 fee='0.2' if quantity else '0',tax='0.1' if quantity else '0'))
        state=step(state,action)
        assert service.engine.get(intent)['state']==state
        b=service.ledger.balances(service.account)
        assert Q(b['holdings'].get('USD:XLK','0'))==quantity
        assert Q(b['unsettled']['USD'])==-quantity*100-(Q(3,10) if quantity else 0)
        assert Q(b['settled']['USD'])==10000 and b['complete']
        with service.ledger.transaction() as c:
            assert not c.execute('SELECT 1 FROM ledger_issues WHERE resolved_at IS NULL').fetchone()
    assert len(service.client.calls)==1+int('REPLACE' in path)


def test_t24_rotation_fences_original(service,tmp_path):
    path=tmp_path/'copy.db'
    backup(service.engine.path,path)
    restored=TradingService(path,service.client,offline=True,clock=service.ledger.clock,market_guard=lambda:True)
    restored.restore_epoch(service.journal_path)
    with restored.ledger.transaction() as conn:
        assert tuple(conn.execute('SELECT halted,checked_generation FROM ledger_accounts').fetchone())==(1,-1)
    with pytest.raises(SafetyError,match='JOURNAL_MISMATCH'):
        service.create(planned(service),QUOTE)
    with pytest.raises(SafetyError,match='JOURNAL_MISMATCH'):
        service.ledger.observe('1',order())
    assert service.client.calls==[]


def test_t22_admin_expiry(ledger):
    from safety import utc
    ledger.admin_authorizer=lambda *scope:(*scope,utc(NOW))
    with pytest.raises(SafetyError,match='ADMIN_EXPIRED'):
        ledger.movement('1','bad',kind='DEPOSIT',source='fixture',cash={'USD':'1'},effective_at=NOW)


@pytest.mark.parametrize('method',['bind','observe','ingest','ack','recover','scan'])
def test_t22_replaced_writer(service,method):
    op=service.create(planned(service),QUOTE)
    book=service.ledger
    with book.transaction() as c:
        c.execute("UPDATE stream_state SET generation='successor'")
    operations={'bind':lambda:book.bind('1','late'), 'observe':lambda:book.observe('1',order()),
                'ingest':lambda:service.ingest(order()),'ack':lambda:service._ack(op,'late'),
                'recover':lambda:service.recover(op),'scan':lambda:service.reconcile(cash_evidence=cash_evidence())}
    with pytest.raises(SafetyError,match='LEASE_LOST'):
        operations[method]()
    with book.transaction() as c:
        assert not c.execute("SELECT 1 FROM ledger_orders").fetchone()
        assert not c.execute("SELECT 1 FROM ledger_links WHERE order_id='late'").fetchone()


def test_t13_plain_text_correction_is_not_authority(tmp_path):
    book=Ledger(tmp_path/'correction.db',clock=lambda:NOW)
    book.bootstrap('1',holdings={},settled={'USD':'1000','KRW':'0'},unsettled=[],cutover=CUTOVER,source='fixture')
    book.observe('1',order(filled='2'))
    with pytest.raises(SafetyError,match='ADMIN'):
        book.observe('1',order(filled='1'),correction_evidence='untrusted')
    assert book.balances('1')['holdings']=={'USD:XLK':'2'}


@pytest.mark.parametrize('via',['engine','daily'])
def test_t24_backup_paths(service,tmp_path,via):
    import live_core
    from contextlib import closing
    if via=='engine':
        path=service.engine.backup(tmp_path/'engine-copy.db')
    else:
        with closing(service.ledger.connect()) as conn:
            path=live_core.backup_database(conn,service.engine.path)
    with closing(Ledger(path).connect()) as db:
        assert db.execute('SELECT quarantine FROM recovery_epoch').fetchone()[0]==1
        assert tuple(db.execute('SELECT halted,checked_generation FROM ledger_accounts').fetchone())==(1,-1)
