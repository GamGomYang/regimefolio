import random

from broker.ledger import Ledger
from test_execution_ledger import order, NOW, CUTOVER
from reference.order_model import Book, apply


def test_seeded_cumulative_book_vs_independent_fraction_model(tmp_path):
    rng = random.Random(20261215)
    ledger = Ledger(tmp_path/'reference.db', clock=lambda: NOW)
    ledger.bootstrap('1', holdings={}, settled={'USD':'1000','KRW':'0'},
                     unsettled=[], cutover=CUTOVER, source='synthetic opening')
    book = Book()
    for i in range(32):
        filled = str(rng.randrange(0, 6))
        event = {'filled':filled, 'amount':str(int(filled)*100), 'fee':'0'}
        book = apply(book, event)
        result = ledger.observe('1', order(filled=filled))
        balances = ledger.balances('1')
        assert balances['holdings'].get('USD:XLK','0') == str(book.holdings)


from fractions import Fraction
from reference.order_model import project, statement
from test_execution_ledger import ledger


def check_statement(ledger, books, **options):
    balances = ledger.balances('1')
    expected = statement(books,1000,100000,**options)
    assert tuple(map(Fraction, (balances['holdings'].get('USD:XLK','0'),
                                balances['unsettled']['USD'], balances['settled']['USD'],
                                balances['settled']['KRW']))) == expected
    with ledger.transaction() as conn:
        disputes = {r[0] for r in conn.execute('SELECT order_id FROM ledger_issues WHERE resolved_at IS NULL')}
    assert disputes == {key for key,book in books.items() if book.disputed}


def test_amount_regression_with_progress(ledger):
    books = {}
    for q, amount in [('1','100'),('2','99')]:
        books = project(books,'a',dict(filled=q,amount=amount))
        ledger.observe('1',order(filled=q,amount=amount))
        check_statement(ledger,books)


def test_replayed_fee_requires_dispute(ledger):
    books = {}
    for fee in ('1','2','1'):
        books = project(books,'a',dict(filled=2,amount=200,fee=fee))
        ledger.observe('1',order(filled='2',fee=fee))
        check_statement(ledger,books)


def test_independent_two_orders_settlement_fx(ledger):
    books = {}
    for key,side,q in [('a','BUY','3'),('b','SELL','1')]:
        books = project(books,key,dict(filled=q,amount=100*int(q),side=side,fee='0.1',tax='0.05'))
        ledger.observe('1',order(key,filled=q,side=side,fee='0.1',tax='0.05'))
        check_statement(ledger,books)
    ledger.movement('1','FX',kind='FX',effective_at=NOW,source='synthetic',
                    cash={'KRW':'-14000','USD':'10'})
    check_statement(ledger,books,fx=[(10,-14000)])
    ledger.clock=lambda:'2025-04-02T15:00:00Z'
    ledger.confirm_settlement('1','a',confirmed_at=ledger.now(),source='synthetic')
    check_statement(ledger,books,settled={'a'},fx=[(10,-14000)])
