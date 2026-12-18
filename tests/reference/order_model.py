"""Pure cumulative statement projection for synthetic USD trades."""
from dataclasses import dataclass, replace
from fractions import Fraction


@dataclass(frozen=True)
class Book:
    filled: Fraction = Fraction(0)
    amount: Fraction = Fraction(0)
    fee: Fraction = Fraction(0)
    tax: Fraction = Fraction(0)
    cash: Fraction = Fraction(0)
    holdings: Fraction = Fraction(0)
    disputed: bool = False
    source: str = ''
    state: str = 'NEW'


def apply(book, event):
    vector = tuple(Fraction(event.get(k, 0)) for k in ('filled','amount','fee','tax'))
    old = book.filled, book.amount, book.fee, book.tax
    source = event.get('source','REST')
    if any(a < b for a,b in zip(vector,old)):
        return replace(book, disputed=book.disputed or source=='REST')
    q, amount, fee, tax = vector
    sign = {'BUY':1,'SELL':-1}[event.get('side','BUY')]
    return Book(*vector, -sign*amount-fee-tax, sign*q, book.disputed, source,
                event.get('state','PARTIAL_FILLED' if q else 'PENDING'))


def project(books, identifier, event):
    return {**books, identifier:apply(books.get(identifier,Book()),event)}


def statement(books, usd, krw, settled=(), fx=()):
    available = Fraction(usd)
    local = Fraction(krw)
    pending = holdings = Fraction(0)
    for identifier, book in books.items():
        holdings += book.holdings
        if identifier in settled:
            available += book.cash
        else:
            pending += book.cash
    for dollars, won in fx:
        assert dollars * won < 0
        available += dollars
        local += won
    return holdings, pending, available, local


# State graph for an offline intent. A cancellation request has no economic leg.
TRANSITIONS = {
    'NEW': {'ACK':'ACCEPTED','LOSS':'UNKNOWN'},
    'ACCEPTED': {'PARTIAL':'PARTIALLY_FILLED','DONE':'FILLED','REJECT':'REJECTED',
                 'CANCEL':'CANCEL_PENDING','REPLACE':'ACCEPTED'},
    'PARTIALLY_FILLED': {'PARTIAL':'PARTIALLY_FILLED','DONE':'FILLED','CANCEL':'CANCEL_PENDING'},
    'CANCEL_PENDING': {'CANCELLED':'CANCELED','DONE':'FILLED'},
    'UNKNOWN': {'LOSS':'UNKNOWN'},
}


def step(state, action):
    return TRANSITIONS[state][action]


def balance_at(entries, cutoff):
    """Independent postings ordered by receipt. Each leg is an economic delta."""
    book = {"shares":Fraction(), "pending":Fraction(), "USD":Fraction(1000), "KRW":Fraction(100000)}
    for receipt, changes in entries:
        if receipt <= cutoff:
            for field, delta in changes.items():
                book[field] += Fraction(delta)
    return book
