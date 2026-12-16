"""Read-only transaction evidence. Never posts entries into the execution ledger."""
from collections import defaultdict
from decimal import Decimal

from safety import SafetyError, decimal

REQUIRED = frozenset(('transactionType marketCountry currency symbol assetClass isinCode quantity '
                      'filledPrice amount commission tax netAmount exchangeRate settlementDate '
                      'settled transactionTime isCancellation').split())
INFLOW = frozenset(('SELL', 'DEPOSIT', 'EXCHANGE_IN', 'DIVIDEND', 'INTEREST'))
OUTFLOW = frozenset(('BUY', 'WITHDRAWAL', 'EXCHANGE_OUT', 'FEE'))
TRANSFER = frozenset(('SECURITIES_TRANSFER_IN', 'SECURITIES_TRANSFER_OUT'))


def collect(fetch_page, *, limit=100, max_pages=1000):
    """Collect all pages from an injected read-only fetcher; discard partial scans."""
    if not 1 <= limit <= 100:
        raise SafetyError('INVALID_PAGE_LIMIT')
    cursor = None
    seen = set()
    rows = []
    for _ in range(max_pages):
        page = fetch_page(cursor=cursor, limit=limit)
        if not isinstance(page, dict) or not isinstance(page.get('transactions'), list) or type(page.get('hasNext')) is not bool:
            raise SafetyError('INVALID_TRANSACTION_PAGE')
        for row in page['transactions']:
            if not isinstance(row, dict) or not REQUIRED <= row.keys():
                raise SafetyError('INVALID_TRANSACTION_ROW')
            rows.append(row)
        if not page['hasNext']:
            if page.get('nextCursor') is not None:
                raise SafetyError('INVALID_TRANSACTION_CURSOR')
            return tuple(rows)
        cursor = page.get('nextCursor')
        if not isinstance(cursor, str) or not cursor or cursor in seen:
            raise SafetyError('INVALID_TRANSACTION_CURSOR')
        seen.add(cursor)
    raise SafetyError('TRANSACTION_PAGE_LIMIT')


def cash_movements(rows):
    """Return directional evidence, not an absolute balance or order linkage."""
    totals = defaultdict(Decimal)
    gaps = set()
    for row in rows:
        if not isinstance(row, dict) or not REQUIRED <= row.keys():
            raise SafetyError('INVALID_TRANSACTION_ROW')
        kind = row['transactionType']
        if kind in TRANSFER:
            gaps.add('SECURITIES_TRANSFER_NO_CASH')
            continue
        if kind not in INFLOW | OUTFLOW or row['currency'] not in {'USD', 'KRW'} or type(row['settled']) is not bool or type(row['isCancellation']) is not bool:
            raise SafetyError('UNKNOWN_TRANSACTION_MEANING')
        if row['netAmount'] is None or isinstance(row['netAmount'], (float, int)):
            raise SafetyError('INVALID_TRANSACTION_AMOUNT')
        amount = decimal(row['netAmount'], zero=True)
        direction = 1 if kind in INFLOW else -1
        if row['isCancellation']:
            direction *= -1
            gaps.add('CANCELLATION_HISTORY_INCOMPLETE')
        if not row['settled']:
            gaps.add('PENDING_NOT_CASH')
            continue
        totals[row['currency']] += direction * amount
    gaps.add('OPENING_BALANCE_REQUIRED')
    gaps.add('STABLE_TRANSACTION_ID_UNAVAILABLE')
    return {'settled_delta': {k: str(v) for k, v in sorted(totals.items())}, 'coverage_gaps': sorted(gaps), 'ready': False}
