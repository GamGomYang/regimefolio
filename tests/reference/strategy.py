"""Independent synthetic signal and self-financing portfolio oracles."""
from fractions import Fraction as Q


def regime(prices, macro):
    closes = list(map(Q, prices['SPY'][-200:]))
    growth = 200 * closes[-1] > sum(closes)
    path = [Q(1)]
    for i in range(-59, 0):
        def gross(symbol):
            return Q(str(prices[symbol][i])) / Q(str(prices[symbol][i-1]))
        numerator = 3*gross('XLE') + gross('XLI') + gross('XLF') + gross('XLB')
        denominator = 2*(gross('XLU') + gross('XLV') + gross('XLP'))
        path.append(path[-1]*numerator/denominator)
    slope = sum((2*i-59)*v for i,v in enumerate(path))
    inflation = macro[-1] > 2 and (macro[-1] > macro[-61] or slope > 0)
    return growth, inflation


def rebalance(cash, holdings, marks, weights, rate):
    values = {k:q*marks[k] for k,q in holdings.items()}
    nav = cash + sum(values.values())
    gross = sum(abs(nav*weights.get(k,0)-values.get(k,0)) for k in set(values)|set(weights))
    net = nav - gross*rate
    shares = {k:net*w/marks[k] for k,w in weights.items()}
    return net, net-sum(shares[k]*marks[k] for k in shares), shares
