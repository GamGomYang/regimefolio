from decimal import Decimal
import pytest
from safety import SafetyError
from broker.target_guard import allowed_delta


def cut(**updates):
    row=dict(weights={'XLK':'0.5','XLP':'0.5'}, prices={'XLK':'100','XLP':'100'},
             holdings={'XLK':'1','XLP':'1'}, open_orders={}, nav='400',
             settled_usd='200', buying_power='200', fee_buffer='0.005',
             signal_at='2025-04-01T14:59:59Z', snapshot_at='2025-04-01T14:59:59Z',
             now='2025-04-01T15:00:00Z', active={'XLK','XLP'})
    row.update(updates)
    return row


def test_exact_target_and_excess_or_reverse():
    c=cut()
    assert allowed_delta(c,'XLK') == 1
    assert allowed_delta(c,'XLP') == 1
    assert allowed_delta(c,'XLK',side='BUY',quantity=1) == 1
    with pytest.raises(SafetyError): allowed_delta(c,'XLK',side='BUY',quantity=2)
    with pytest.raises(SafetyError): allowed_delta(c,'XLK',side='SELL',quantity=1)


def test_pending_buy_consumes_target_and_stale_blocks():
    with pytest.raises(SafetyError): allowed_delta(cut(open_orders={'XLK':'1'}),'XLK',side='BUY',quantity=1)
    with pytest.raises(SafetyError): allowed_delta(cut(snapshot_at='2025-04-01T14:59:00Z'),'XLK')


def test_sell_before_buy_and_settled_cash():
    c=cut(holdings={'XLK':'3','XLP':'0'},settled_usd='100',buying_power='200')
    assert allowed_delta(c,'XLK') == -1
    with pytest.raises(SafetyError): allowed_delta(c,'XLP',side='BUY',quantity=2)


def test_quantity_cap_independent_of_cash_limit():
    c=cut(nav='600', settled_usd='400', buying_power='400')
    assert allowed_delta(c,'XLK') == 2
    with pytest.raises(SafetyError, match='TARGET_QUANTITY_EXCEEDED'):
        allowed_delta(c,'XLK',side='BUY',quantity=3)


def test_reverse_with_sellable():
    with pytest.raises(SafetyError,match='TARGET_QUANTITY_EXCEEDED'):
        allowed_delta(cut(sellable={'XLK':'1'}),'XLK',side='SELL',quantity=1)


def test_reserved_limit_and_unsettled():
    c=cut(weights={'XLK':'1'},holdings={},nav='202',settled_usd='202',buying_power='202',
          open_orders=[dict(symbol='XLK',remaining='1',side='BUY',limit='105')])
    with pytest.raises(SafetyError,match='INSUFFICIENT_SETTLED_CASH'):
        allowed_delta(c,'XLK',side='BUY',quantity=1)
    c.update(open_orders=[],settled_usd='100',unsettled_usd='102')
    with pytest.raises(SafetyError,match='INSUFFICIENT_SETTLED_CASH'):
        allowed_delta(c,'XLK',side='BUY',quantity=1)
    c.update(open_orders=[dict(symbol='XLK',remaining='1',side='SELL',limit='99')])
    with pytest.raises(SafetyError,match='OPPOSITE_PENDING'):
        allowed_delta(c,'XLK',side='BUY',quantity=1)


def test_exact_floor_and_tick():
    c = cut(holdings={},weights={'XLK':'1'},nav='299.99999999999999999999999999999',
            settled_usd='299.99999999999999999999999999999')
    assert allowed_delta(c,'XLK') == 2
    with pytest.raises(SafetyError,match='INVALID_ORDER_INCREMENT'):
        allowed_delta(dict(c,limit='100.001'),'XLK',side='BUY',quantity=1)
