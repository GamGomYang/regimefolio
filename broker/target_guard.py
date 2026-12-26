"""Exact, side-aware sizing. No dispatch authority."""
from fractions import Fraction
from safety import SafetyError, decimal, fresh


def number(value, zero=False):
    if isinstance(value, float):
        raise SafetyError('INVALID_NUMBER')
    return Fraction(decimal(value, zero=zero))


def units(value):
    q = number(value, True)
    if q.denominator != 1:
        raise SafetyError('INVALID_ORDER_INCREMENT')
    return int(q)


def limit_price(value):
    price = number(value)
    if (price * (100 if price >= 1 else 10000)).denominator != 1:
        raise SafetyError('INVALID_ORDER_INCREMENT')
    return price


def target_units(budget, weight, price):
    return number(budget) * number(weight, True) // number(price)


def rebalance(cut):
    """Return one executable phase. Reserve each proposed buy for subsequent legs."""
    deltas = {s: allowed_delta(cut, s) for s in sorted(cut['active'])}
    selling = any(q < 0 for q in deltas.values())
    pending = list(cut['open_orders'])
    rows = []
    for symbol, delta in deltas.items():
        if not delta or (delta < 0) != selling:
            continue
        side = 'SELL' if selling else 'BUY'
        limit = cut['limits'][symbol]
        limit_price(limit)
        allowed_delta(dict(cut, open_orders=pending, limit=limit), symbol,
                      side=side, quantity=abs(delta))
        rows.append(dict(symbol=symbol, side=side, quantity=str(abs(delta)), limit=limit))
        pending.append(dict(symbol=symbol, side=side, remaining=str(abs(delta)), limit=limit))
    return rows


def allowed_delta(cut, symbol, *, side=None, quantity=None):
    now = cut['now']
    fresh(cut.get('checked_at', cut.get('signal_at')), now, 30)
    fresh(cut['snapshot_at'], now, 30)
    active = set(cut['active'])
    weights = {k: number(v, True) for k, v in cut['weights'].items()}
    if sum(weights.values()) != 1 or (set(weights) | set(cut['holdings']) | {symbol}) - active:
        raise SafetyError('UNVERIFIED_TARGET')
    prices = {k: number(cut['prices'][k]) for k in active}
    held = {k: units(cut['holdings'].get(k, 0)) for k in active}
    settled = number(cut['settled_usd'], True)
    power = number(cut['buying_power'], True)
    fee = number(cut['fee_buffer'], True)
    nav = number(cut['nav'])
    net = str(cut.get('unsettled_usd', '0'))
    unsettled = -number(net[1:], True) if net.startswith('-') else number(net, True)
    if fee > 1 or sum((held[k]*prices[k] for k in active), settled + unsettled) != nav:
        raise SafetyError('UNVERIFIED_PORTFOLIO_VALUE')
    reserved = pending_buy = pending_sell = 0
    orders = cut['open_orders']
    if orders != {} and not isinstance(orders, (list, tuple)):
        raise SafetyError('ORDER_DETAILS_REQUIRED')
    for order in orders:
        k, direction = order['symbol'], order['side']
        q = units(order['remaining'])
        if k not in active or not q or direction not in ('BUY', 'SELL'):
            raise SafetyError('INVALID_RESERVATION')
        if direction == 'BUY':
            reserved += q * limit_price(order['limit']) * (1 + fee)
            if k == symbol:
                pending_buy += q
        elif k == symbol:
            pending_sell += q
    target = target_units(cut['nav'], cut['weights'].get(symbol, 0), cut['prices'][symbol])
    delta = target - held[symbol] - pending_buy + pending_sell
    if (delta > 0 and pending_sell) or (delta < 0 and pending_buy):
        raise SafetyError('OPPOSITE_PENDING')
    if quantity is None and side is None:
        return delta
    if side not in ('BUY', 'SELL'):
        raise SafetyError('TARGET_DIRECTION_MISMATCH')
    signed = units(quantity) * (1 if side == 'BUY' else -1)
    if not signed or not delta or (signed > 0) != (delta > 0) or abs(signed) > abs(delta):
        raise SafetyError('TARGET_QUANTITY_EXCEEDED')
    if signed > 0:
        if any(item['side'] == 'SELL' for item in orders):
            raise SafetyError('SELL_BEFORE_BUY_REQUIRED')
        cost = signed * limit_price(cut.get('limit', cut['prices'][symbol])) * (1 + fee)
        if cost + reserved > min(settled, settled + unsettled, power):
            raise SafetyError('INSUFFICIENT_SETTLED_CASH')
    elif -signed > min(held[symbol]-pending_sell, units(cut.get('sellable', {}).get(symbol, 0))):
        raise SafetyError('INSUFFICIENT_SELLABLE_QUANTITY')
    return signed
