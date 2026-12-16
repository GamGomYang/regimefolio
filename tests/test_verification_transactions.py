from copy import deepcopy

import pytest

from broker.transactions import collect, cash_movements
from safety import SafetyError


def row(kind='DEPOSIT', amount='10', settled=True):
    value = dict.fromkeys(('transactionType marketCountry currency symbol assetClass isinCode quantity '
                            'filledPrice amount commission tax netAmount exchangeRate settlementDate '
                            'settled transactionTime isCancellation').split())
    value.update(transactionType=kind, marketCountry='US', currency='USD', amount=amount,
                 commission='0', tax='0', netAmount=amount, settlementDate='2026-12-15',
                 settled=settled, isCancellation=False)
    return value


def test_t16_short_page_with_next_cursor_and_cash_direction():
    pages = {None: {'transactions': [row()], 'hasNext': True, 'nextCursor': 'opaque'},
             'opaque': {'transactions': [row('WITHDRAWAL', '3')], 'hasNext': False, 'nextCursor': None}}
    result = cash_movements(collect(lambda **kwargs: deepcopy(pages[kwargs['cursor']])))
    assert result['settled_delta'] == {'USD': '7'}
    assert result['ready'] is False


def test_t16_repeated_cursor_discards_partial_scan():
    with pytest.raises(SafetyError, match='CURSOR'):
        collect(lambda **kwargs: {'transactions': [row()], 'hasNext': True, 'nextCursor': 'same'})


def test_t16_pending_and_cancellation_do_not_certify_balance():
    canceled = row()
    canceled['isCancellation'] = True
    result = cash_movements([row('BUY', '4', False), canceled])
    assert result['settled_delta'] == {'USD': '-10'}
    assert 'PENDING_NOT_CASH' in result['coverage_gaps']
