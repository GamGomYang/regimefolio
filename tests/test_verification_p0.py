"""Independent safety expectations for the three observed audit failures."""
import pytest

from safety import SafetyError, fresh, utc
from test_execution_service import service, planned, QUOTE, FakeToss, cash_evidence
from broker.execution import TradingService
from test_execution_ledger import ledger, order


def test_t18_halt_before_dispatch_sends_nothing(service):
    intent = planned(service)
    transmit = service._transmit

    def halt_at_boundary(operation):
        service.ledger.halt(service.account)
        return transmit(operation)

    service._transmit = halt_at_boundary
    service.create(intent, QUOTE)
    assert service.client.calls == []


def test_t13_old_rest_digest_after_progress_blocks(ledger):
    assert ledger.observe('1', order(filled='2')) == 'APPLIED'
    assert ledger.observe('1', order(filled='5')) == 'APPLIED'
    assert ledger.observe('1', order(filled='2')) == 'CUMULATIVE_REGRESSION'
    assert ledger.balances('1')['holdings'] == {'USD:XLK': '5'}


def test_t09_missing_observation_time_is_rejected():
    with pytest.raises(SafetyError, match='MISSING_TIME'):
        fresh(None, utc('2025-04-01T15:00:00Z'), 30)


def test_t21_foreign_operation_rejected_before_broker_query(service):
    operation = service.create(planned(service), QUOTE)
    other_client = FakeToss()
    other_client.account = '2'
    other_client.order = lambda _: pytest.fail('FOREIGN_QUERY')
    other = TradingService(service.engine.path, other_client, clock=service.ledger.clock,
                           market_guard=lambda: True)
    with pytest.raises(SafetyError, match='FOREIGN_OPERATION'):
        other.recover(operation, proof={'order_id': 'anything'})
    assert other_client.calls == []


def test_t25_failed_power_scan_invalidates_previous_snapshot(service):
    def unavailable(_currency):
        raise TimeoutError('synthetic power failure')

    service.client.buying_power = unavailable
    with pytest.raises(TimeoutError):
        service.reconcile(cash_evidence=cash_evidence())
    with service.ledger.transaction() as conn:
        account = conn.execute('SELECT reconciled FROM broker_accounts WHERE account=?', ('1',)).fetchone()
        ledger = conn.execute('SELECT checked_generation,generation FROM ledger_accounts WHERE account=?', ('1',)).fetchone()
    assert account['reconciled'] == 0
    assert ledger['checked_generation'] != ledger['generation']


def test_t22_old_stream_owner_cannot_change_ledger(ledger):
    from broker.stream import OrderStream
    from test_order_stream import Client
    old = OrderStream(ledger, Client(), synchronize=lambda: True)
    new = OrderStream(ledger, Client(), synchronize=lambda: True)
    old._claim()
    with ledger.transaction() as conn:
        conn.execute("UPDATE stream_state SET updated_at='2025-04-01T14:58:00Z'")
    new._claim()
    with pytest.raises(SafetyError, match='STREAM_LEASE_LOST'):
        ledger.observe('1', order(), source='WS', expected_generation=old.generation)
    assert new.generation != old.generation
    assert ledger.observe('1', order(), source='WS', expected_generation=new.generation) == 'APPLIED'


def test_t21_local_receipt_without_external_verifier_stays_unknown(service):
    service.client.lose = True
    op = service.create(planned(service), QUOTE)
    service.client.verify_receipt = None
    proof = {'account':service.account,'operation':op,'kind':'BROKER_RECEIPT', 'request_hash':service.operation(op)['request_hash'],
             'reference':'untrusted local text', 'order_id':next(iter(service.client.rows))}
    with pytest.raises(SafetyError, match='RECEIPT_AUTHENTICITY_UNVERIFIED'):
        service.recover(op, proof=proof)
    assert service.operation(op)['state'] == 'UNKNOWN'


def test_t18_dispatch_right_cannot_be_consumed_twice(service):
    op = service.create(planned(service), QUOTE)
    with pytest.raises(SafetyError, match='DISPATCH_NOT_AUTHORIZED'):
        service._transmit(op)
    assert len(service.client.calls) == 1


def test_t25_superseded_scan(service):
    original = service.client.holdings
    def overlap():
        service.client.holdings = original
        independent = TradingService(service.engine.path, service.client, offline=True,
                                     clock=service.ledger.clock)
        independent.ledger.owner.set('test')
        assert independent.reconcile(cash_evidence=cash_evidence())
        return original()
    service.client.holdings = overlap
    with pytest.raises(SafetyError, match='STALE_SCAN'):
        service.reconcile(cash_evidence=cash_evidence())


def test_t25_fill_before_publish(service):
    original = service.client.holdings
    def overlap():
        service.ledger.observe(service.account,order(filled='1'))
        return original()
    service.client.holdings = overlap
    assert service.reconcile(cash_evidence=cash_evidence()) is False


def test_t22_expired_without_successor(service):
    with service.ledger.transaction() as conn:
        conn.execute("UPDATE stream_state SET updated_at='2025-04-01T14:58:30Z'")
    with pytest.raises(SafetyError, match='LEASE_LOST'):
        service.ledger.bind(service.account,'late')
    with pytest.raises(SafetyError, match='LEASE_LOST'):
        service.ingest(order())


def test_t18_revised_plan(service):
    intent = planned(service)
    with service.ledger.transaction() as conn:
        conn.execute("UPDATE signal_provenance SET input_hash='changed'")
    with pytest.raises(SafetyError, match='PLAN_PROVENANCE_CHANGED'):
        service.create(intent,QUOTE)
    assert not service.client.calls


def test_t19_changed_epoch_aborts(service):
    transmit = service._transmit
    def invalidate(op):
        with service.ledger.transaction() as conn:
            conn.execute("UPDATE scan_epoch SET scan_id='changed'")
        transmit(op)
    service._transmit = invalidate
    op = service.create(planned(service),QUOTE)
    assert service.operation(op)['state'] == service.recover(op) == 'ABORTED'
    assert not service.client.calls


def test_t18_old_plan_after_rescan(service):
    intent = planned(service)
    assert service.reconcile(cash_evidence=cash_evidence())
    with pytest.raises(SafetyError,match='PLAN_CUT_CHANGED'):
        service.create(intent, QUOTE)
    assert not service.client.calls


def test_t25_watermark_change(service):
    original = service.client.holdings
    def overlap():
        with service.ledger.transaction() as conn:
            conn.execute("UPDATE stream_state SET last_rx='new'")
        return original()
    service.client.holdings = overlap
    with pytest.raises(SafetyError,match='STALE_WATERMARK'):
        service.reconcile(cash_evidence=cash_evidence())


@pytest.mark.parametrize('action',['CREATE','MODIFY'])
def test_t07_missing_valuation(service,action):
    from test_execution_service import accepted
    if action == 'MODIFY':
        intent,_ = accepted(service)
    cash = cash_evidence()
    cash.pop('nav')
    assert service.reconcile(cash_evidence=cash)
    before = list(service.client.calls)
    with pytest.raises(SafetyError,match='INVALID_NUMBER'):
        if action == 'MODIFY':
            service.modify(intent,101,QUOTE)
        else:
            service.create(planned(service),QUOTE)
    assert service.client.calls == before


def test_t21_unauthenticated_mode_cannot_recover(service):
    service.client.lose = True
    op = service.create(planned(service), QUOTE)
    service.client.verify_receipt = lambda *args: True
    regular = TradingService(service.engine.path,service.client,clock=service.ledger.clock)
    regular.ledger.owner.set('test')
    proof = dict(account=service.account,operation=op,kind='BROKER_RECEIPT',
                 request_hash=service.operation(op)['request_hash'],
                 reference='untrusted',order_id=next(iter(service.client.rows)))
    with pytest.raises(SafetyError,match='AUTHENTICITY'):
        regular.recover(op,proof=proof)
    assert regular.operation(op)['state']=='UNKNOWN'


def test_t22_expiry_at_commit_rolls_back(service):
    service.ledger.clock = lambda:'2025-04-01T15:01:29.999Z'
    with pytest.raises(SafetyError,match='LEASE_LOST'):
        with service.ledger.writer(service.account) as conn:
            conn.execute('UPDATE ledger_accounts SET generation=generation+1')
            service.ledger.clock = lambda:'2025-04-01T15:01:30Z'
    with service.ledger.transaction() as conn:
        assert conn.execute('SELECT generation=checked_generation FROM ledger_accounts').fetchone()[0]


def test_t22_admin_during_stream_rejected(service):
    with pytest.raises(SafetyError,match='LEASE_LOST'):
        service.ledger.movement(service.account,'late',kind='DEPOSIT',
                                effective_at=cash_evidence()['observed_at'],source='test',cash={'USD':'1'})
    with pytest.raises(SafetyError,match='LEASE_LOST'):
        service.ledger.confirm_settlement(service.account,'late',
                                          confirmed_at=cash_evidence()['observed_at'],source='test')


def test_t20_abort_cancel_is_not_unknown(service):
    from test_execution_service import accepted
    intent,_ = accepted(service)
    transmit = service._transmit
    def invalidate(op):
        service.ledger.halt(service.account)
        transmit(op)
    service._transmit = invalidate
    op = service.cancel(intent)
    assert service.recover(op,proof={'kind':'BROKER_RECEIPT'}) == 'ABORTED'
    assert [action for action,_ in service.client.calls] == ['CREATE']
