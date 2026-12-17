"""Shared production boundary checks for the daily and research paths."""
from fractions import Fraction
import numpy as np
import pandas as pd
from safety import SafetyError


def validate(prices, macro, positive, negative):
    index = prices.index
    if (not isinstance(index,pd.DatetimeIndex) or not index.is_unique or
            not index.is_monotonic_increasing or not index.equals(macro.index)
            or not prices.columns.is_unique or index.hasnans):
        raise SafetyError('INVALID_SIGNAL_INDEX')
    symbols = {'SPY',*positive,*negative}
    if not symbols.issubset(prices):
        raise SafetyError('INCOMPLETE_SIGNAL')
    for name in sorted(symbols):
        series = prices[name].dropna()
        if (series.empty or len(series)!=len(prices.loc[series.index[0]:])
                or not np.isfinite(series).all() or (series<=0).any()):
            raise SafetyError('INVALID_SIGNAL_PRICES')
    start = macro.first_valid_index()
    if start is None or not np.isfinite(macro.loc[start:]).all():
        raise SafetyError('INVALID_SIGNAL_MACRO')


def growth(spy, mean):
    result = spy > mean
    near = np.flatnonzero(np.isclose(spy, mean, rtol=1e-12, atol=0))
    for i in near:
        values = [Fraction(str(x)) for x in spy.iloc[i-199:i+1]]
        result.iloc[i] = values[-1]*200 > sum(values)
    return result


def precise_slopes(prices, indicator, slopes, positive, negative):
    # Use the FP tolerance only to select recomputation, never to classify a sign.
    scale = indicator.abs().rolling(60).max()
    near = np.flatnonzero((slopes.abs() <= 1e-12*scale).to_numpy())
    if not len(near):
        return slopes
    weights = [{k:Fraction(v).limit_denominator(1000000) for k,v in basket.items()}
               for basket in (positive,negative)]
    if any(sum(w.values()) != 1 for w in weights):
        raise SafetyError('INVALID_BASKET')
    symbols = sorted(set(positive)|set(negative))
    values = prices[symbols].to_dict('list')
    ratios = {}
    def ratio(j):
        if j not in ratios:
            gross = {k:Fraction(str(values[k][j]))/Fraction(str(values[k][j-1])) for k in symbols}
            p,n = [sum(v*gross[k] for k,v in w.items()) for w in weights]
            ratios[j] = p/n
        return ratios[j]
    out = slopes.copy()
    for i in near:
        # The first indicator level is a positive scale factor.
        level = Fraction(1)
        numerator = Fraction(-59)
        for j in range(1,60):
            level *= ratio(i-59+j)
            numerator += (2*j-59)*level
        slope = float(numerator / 35990) * indicator.iloc[i-59]
        if numerator and not slope:
            raise SafetyError('UNRESOLVED_SLOPE')
        out.iloc[i] = slope
    return out
