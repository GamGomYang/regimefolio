"""Durable create/cancel/replace coordinator; no automatic retry of writes.

Use a dedicated execution DB, not the manual portfolio database. Dispatch requires explicit offline mode and a synthetic client.
Production writes stay disabled pending independent certification.
"""
from contextlib import closing
from decimal import Decimal
from datetime import date
from broker.target_guard import allowed_delta
from broker.toss import TossClient
import hashlib
import json
import sqlite3
import uuid

from broker import witness
from broker.engine import Engine, ACTIVE
from broker.ledger import Ledger, canonical, amounts, TERMINAL
from safety import SafetyError, decimal, utc, fresh
import live_core

SCHEMA = """
CREATE TABLE IF NOT EXISTS dispatch_seals(
 op TEXT PRIMARY KEY, digest TEXT NOT NULL, quote TEXT NOT NULL, aborted INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS receipt_use(digest TEXT PRIMARY KEY, op TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS execution_operations(
 id TEXT PRIMARY KEY, intent_id TEXT NOT NULL REFERENCES order_intents(id),
 kind TEXT NOT NULL CHECK(kind IN ('CREATE','CANCEL','MODIFY')),
 state TEXT NOT NULL CHECK(state IN ('SUBMITTING','UNKNOWN','ACKNOWLEDGED','CONFIRMED','REJECTED')),
 predecessor TEXT, response_id TEXT, request TEXT NOT NULL, request_hash TEXT NOT NULL,
 created_at TEXT NOT NULL, evidence TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS one_pending_operation ON execution_operations(intent_id)
 WHERE state IN ('SUBMITTING','UNKNOWN','ACKNOWLEDGED');
CREATE UNIQUE INDEX IF NOT EXISTS one_create_per_intent ON execution_operations(intent_id) WHERE kind='CREATE';
CREATE TABLE IF NOT EXISTS execution_links(
 account TEXT NOT NULL, order_id TEXT NOT NULL, intent_id TEXT NOT NULL,
 operation_id TEXT NOT NULL REFERENCES execution_operations(id), role TEXT NOT NULL,
 PRIMARY KEY(account,order_id));
"""


class TradingService:
    def __init__(self,path,client,*,clock=lambda:utc(),limits=None,market_db=None,market_guard=None,replacement_semantics=None,replacement_evidence=None,offline=False,journal_path=None):
        self.offline = offline is True and not isinstance(client,TossClient)
        self.journal_path = journal_path or str(path)+'.dispatch.db'
        self.engine=Engine(path,clock=clock,limits=limits)
        self.ledger=Ledger(path,clock=clock)
        self.client=client
        self.account=str(client.account)
        self.market_db=market_db
        self.market_guard=market_guard
        self.replacement_semantics=replacement_semantics
        self.replacement_evidence=replacement_evidence
        with closing(self.ledger.connect()) as conn: conn.executescript(SCHEMA+witness.SCHEMA)

        if self.offline:
            self.ledger.epoch_guard = self._writer_epoch

    def _writer_epoch(self,conn,account):
        if conn.execute('SELECT 1 FROM recovery_epoch WHERE account=?',(account,)).fetchone():
            witness.check(conn,account,self.journal_path)

    def _market_ready(self):
        if self.market_guard is not None:
            if self.market_guard() is not True:raise SafetyError('MARKET_NOT_READY')
            return
        if self.market_db is None:raise SafetyError('MARKET_DATABASE_REQUIRED')
        with closing(sqlite3.connect(f'file:{self.market_db}?mode=ro',uri=True)) as conn:
            if live_core.validate_market(conn,now=self.ledger.now()):raise SafetyError('MARKET_NOT_READY')
            sql='SELECT s.signal_date,p.input_hash,s.target_weights,s.code_version FROM live_signal_snapshots s JOIN signal_provenance p USING(signal_date) WHERE s.is_month_end=1 ORDER BY s.signal_date DESC LIMIT 1'
            current=conn.execute(sql).fetchone()
            if not current or conn.execute('SELECT 1 FROM signal_revisions WHERE signal_date=?',(current[0],)).fetchone():raise SafetyError('SIGNAL_REVIEW_REQUIRED')
            with closing(self.ledger.connect()) as execution:
                copied=execution.execute(sql).fetchone()
                if not copied or tuple(copied)!=tuple(current):raise SafetyError('SIGNAL_PROVENANCE_MISMATCH')

    def _enabled(self):
        if getattr(self.client,'allow_orders',False) is not True:
            raise SafetyError('LIVE_ORDER_TRANSPORT_DISABLED')
        if not self.account or self.client.account!=self.account:
            raise SafetyError('ACCOUNT_MISMATCH')

    def operation(self,operation_id):
        with self.ledger.transaction() as conn:
            row=conn.execute('SELECT x.* FROM execution_operations x JOIN order_intents i ON i.id=x.intent_id WHERE x.id=? AND i.account=?',(operation_id,self.account)).fetchone()
            if not row: raise SafetyError('UNKNOWN_OR_FOREIGN_OPERATION')
            result=dict(row)
            if conn.execute('SELECT 1 FROM dispatch_seals WHERE op=? AND aborted=1',(operation_id,)).fetchone():
                result['state']='ABORTED'
            return result

    def _ready(self,conn):
        self.ledger.ready(self.account,conn)
        account=conn.execute('SELECT * FROM ledger_accounts WHERE account=?',(self.account,)).fetchone()
        if account['halted']: raise SafetyError('ACCOUNT_HALTED')
        stream=conn.execute('SELECT * FROM stream_state WHERE account=?',(self.account,)).fetchone()
        if not stream or stream['state']!='READY': raise SafetyError('STREAM_NOT_READY')
        fresh(stream['updated_at'],self.ledger.now(),30)
        if conn.execute("SELECT 1 FROM execution_operations x JOIN order_intents o ON o.id=x.intent_id WHERE o.account=? AND x.state IN ('SUBMITTING','UNKNOWN','ACKNOWLEDGED')",(self.account,)).fetchone():
            raise SafetyError('UNRESOLVED_OPERATION')

    def restore_epoch(self, journal_path, *, expected_anchor=None):
        # Explicit offline recovery still requires a new stream and reconciliation.
        if not self.offline:
            raise SafetyError('RESTORE_DISABLED')
        with self.ledger.transaction() as conn:
            if conn.execute("SELECT 1 FROM execution_operations WHERE state IN ('SUBMITTING','UNKNOWN','ACKNOWLEDGED')").fetchone():
                raise SafetyError('UNRESOLVED_OPERATION')
            witness.check(conn,self.account,journal_path,restore=True,expected_anchor=expected_anchor)
            conn.execute('UPDATE ledger_accounts SET halted=1,checked_generation=-1 WHERE account=?',(self.account,))
            conn.execute('UPDATE broker_accounts SET stopped=1,reconciled=0 WHERE account=?',(self.account,))
            conn.execute("UPDATE stream_state SET state='DISCONNECTED',generation=NULL WHERE account=?",(self.account,))
            conn.execute('DELETE FROM scan_epoch WHERE account=?',(self.account,))
        self.journal_path=journal_path

    def enable(self):
        """Explicit local release after read-only verification. Doesn't send an order."""
        if not self.offline:
            raise SafetyError('VERIFIED_CUT_REQUIRED')
        with self.ledger.writer(self.account) as conn:
            self.ledger.ready(self.account,conn)
            stream=conn.execute('SELECT state,updated_at FROM stream_state WHERE account=?',(self.account,)).fetchone()
            if not stream or stream['state']!='READY':raise SafetyError('STREAM_NOT_READY')
            fresh(stream['updated_at'],self.ledger.now(),30)
            if conn.execute("SELECT 1 FROM execution_operations x JOIN order_intents o ON o.id=x.intent_id WHERE o.account=? AND x.state IN ('SUBMITTING','UNKNOWN','ACKNOWLEDGED')",(self.account,)).fetchone():raise SafetyError('UNRESOLVED_OPERATION')
            witness.enroll(conn,self.account,self.journal_path)
            witness.check(conn,self.account,self.journal_path)
            conn.execute('UPDATE ledger_accounts SET halted=0 WHERE account=?',(self.account,))
            conn.execute('UPDATE broker_accounts SET stopped=0 WHERE account=?',(self.account,))

    def _chain_totals(self,conn,intent):
        filled=spent=Decimal(0)
        rows=conn.execute('''SELECT l.order_id,l.payload,r.semantics FROM ledger_orders l
            JOIN execution_links x ON x.account=l.account AND x.order_id=l.order_id
            JOIN ledger_links r ON r.account=l.account AND r.order_id=l.order_id
            WHERE x.intent_id=? AND l.account=? AND l.role='TRADE' ''',(intent,self.account))
        for entry in rows:
            snapshot=json.loads(entry['payload'])
            if snapshot['status'] in {'REPLACE_REJECTED','CANCEL_REJECTED'}:
                continue
            q,a,f,t=amounts(snapshot)
            if entry['semantics']=='CARRY_FORWARD':
                base=self.ledger._fixed_cut(conn,self.account,entry['order_id'])
                q,a,f,t=(x-y for x,y in zip((q,a,f,t),amounts(base)))
            filled+=q
            spent+=a+f+t
        return filled,spent

    def _authorization(self, conn, intent_id, kind, request, quote):
        """Only synthetic evidence is supported until a certified provider exists."""
        now = self.ledger.now()
        row = conn.execute('SELECT * FROM order_intents WHERE id=? AND account=?',
                           (intent_id,self.account)).fetchone()
        account = conn.execute('SELECT * FROM ledger_accounts WHERE account=?',(self.account,)).fetchone()
        broker = conn.execute('SELECT * FROM broker_accounts WHERE account=?',(self.account,)).fetchone()
        stream = conn.execute('SELECT * FROM stream_state WHERE account=?',(self.account,)).fetchone()
        if not row or account['halted'] or broker['stopped'] or not broker['reconciled']:
            raise SafetyError('ACCOUNT_BLOCKED')
        if not stream or stream['state'] != 'READY':
            raise SafetyError('STREAM_NOT_READY')
        if self.ledger.owner.get() != stream['generation']:
            raise SafetyError('STREAM_LEASE_LOST')
        fresh(stream['updated_at'],now,30)
        fresh(account['checked_at'],now,30)
        fresh(broker['snapshot_at'],now,30)
        epoch = conn.execute('SELECT scan_id FROM scan_epoch WHERE account=?',(self.account,)).fetchone()
        if not epoch or not self.offline:
            raise SafetyError('VERIFIED_CUT_REQUIRED')
        witness.check(conn,self.account,self.journal_path)
        gross = Decimal(0)
        vector = [tuple(row),tuple(account),tuple(broker),tuple(stream),epoch[0],kind,request,quote]
        if kind != 'CANCEL':
            fresh(quote['timestamp'],now,self.engine.limits.quote_age_seconds)
            signal = conn.execute('SELECT s.signal_date,s.target_weights,s.code_version,p.input_hash,p.confirmed_at FROM live_signal_snapshots s JOIN signal_provenance p USING(signal_date) WHERE is_month_end=1 ORDER BY signal_date DESC LIMIT 1').fetchone()
            day = now.tz_convert('America/New_York').date()
            cal = live_core.nyse_calendar()
            if not cal.is_session(day) or not cal.session_open(day) <= now < cal.session_close(day):
                raise SafetyError('OUTSIDE_REGULAR_SESSION')
            if (not signal or signal[0]!=row['signal_date'] or not 0 <= (day-date.fromisoformat(signal[0])).days <= 7
                    or utc(signal[4])>now or conn.execute('SELECT 1 FROM signal_revisions WHERE signal_date=?',(signal[0],)).fetchone()):
                raise SafetyError('SIGNAL_REVIEW_REQUIRED')
            plan = conn.execute('SELECT provenance FROM plan_signal WHERE intent=?',(intent_id,)).fetchone()
            if not plan or plan[0] != json.dumps(tuple(signal)):
                raise SafetyError('PLAN_PROVENANCE_CHANGED')
            if kind == 'CREATE':
                saved = conn.execute('SELECT snapshot FROM plan_cut WHERE intent=?',(intent_id,)).fetchone()
                if not saved or saved[0] != self.engine.execution_cut(conn,self.account):
                    raise SafetyError('PLAN_CUT_CHANGED')
            snap = json.loads(broker['snapshot'])
            cash = json.loads(account['checked_cash'])
            balances = self.ledger._balances(conn,self.account,now)
            symbol = row['symbol']
            if any(Decimal(cash[k]['KRW']) for k in ('settled','unsettled')):
                raise SafetyError('FX_VALUATION_REQUIRED')
            if not balances['complete'] or any(not key.startswith('USD:') for key in balances['holdings']):
                raise SafetyError('UNVERIFIED_PORTFOLIO_VALUE')
            held = {key[4:]:v for key,v in balances['holdings'].items()}
            orders = []
            remaining = Decimal(row['quantity'])
            found = False
            for item in snap['open']:
                if kind == 'MODIFY' and item['id']==row['broker_id']:
                    remaining = Decimal(item['remaining'])
                    found = True
                else:
                    orders.append(item)
            if kind == 'MODIFY' and (not found or remaining > Decimal(row['quantity'])):
                raise SafetyError('INVALID_RESERVATION')
            spent = Decimal(0)
            if kind=='MODIFY':
                parent=conn.execute('''SELECT l.payload FROM ledger_orders l
                    JOIN execution_links x ON l.account=x.account AND l.order_id=x.order_id
                    WHERE x.intent_id=? AND l.account=? AND l.order_id=? AND x.role='TRADE' ''',
                    (intent_id,self.account,row['broker_id'])).fetchone()
                if not parent or request['order_id']!=row['broker_id']:
                    raise SafetyError('UNVERIFIED_PARENT')
                snapshot=json.loads(parent[0])
                filled,spent=self._chain_totals(conn,intent_id)
                if (snapshot['status'] not in {'PENDING','PARTIAL_FILLED'}
                        or remaining != Decimal(row['quantity'])-filled or remaining<=0):
                    raise SafetyError('UNVERIFIED_REMAINDER')
            gross=remaining*decimal(request['price'])
            if spent+gross*(1+self.engine.limits.fee_buffer)>self.engine.limits.order_usd:
                raise SafetyError('ORDER_LIMIT')
            submitted=sum((Decimal(r[0]) for r in conn.execute(
                'SELECT gross FROM dispatch_log WHERE account=? AND day=?',
                (self.account,day.isoformat()))),Decimal(0))
            if submitted+gross>self.engine.limits.daily_usd:
                raise SafetyError('DAILY_LIMIT')
            vector.extend([str(spent),str(gross),str(submitted)])
            if (cal.previous_session(day).date().isoformat() != signal[0]
                    or not cal.session_close(signal[0]) <= utc(signal[4]) < cal.session_open(day)):
                raise SafetyError('INELIGIBLE_SIGNAL_SESSION')
            weights = json.loads(signal[1],parse_float=str)
            active = set(weights) | set(held) | {symbol} | {o['symbol'] for o in orders}
            if not active <= set(live_core.TRADE_TICKERS):
                raise SafetyError('UNVERIFIED_TARGET')
            prices = {}
            for mark in [quote, *quote.get('portfolio', [])]:
                ticker = mark['symbol']
                if ticker in prices or mark.get('currency') != 'USD':
                    raise SafetyError('QUOTE_MISMATCH')
                fresh(mark['timestamp'], now, self.engine.limits.quote_age_seconds)
                prices[ticker] = mark['lastPrice']
            if not active <= prices.keys():
                raise SafetyError('INCOMPLETE_PORTFOLIO_PRICES')
            cut = dict(active=active,weights=weights,prices=prices,
                       nav=snap['nav'],holdings=held,settled_usd=cash['settled']['USD'],
                       unsettled_usd=cash['unsettled']['USD'],
                       buying_power=snap['buying_power'],sellable=snap['sellable'],open_orders=orders,
                       fee_buffer=str(self.engine.limits.fee_buffer),limit=request['price'],
                       checked_at=account['checked_at'],snapshot_at=broker['snapshot_at'],now=now)
            signed = allowed_delta(cut,symbol,side=row['side'],quantity=remaining)
            if signed > 0 and any(allowed_delta(cut, other) < 0 for other in active - {symbol}):
                raise SafetyError('SELL_BEFORE_BUY_REQUIRED')
            if signed != remaining * (1 if row['side']=='BUY' else -1):
                raise SafetyError('TARGET_QUANTITY_EXCEEDED')
            vector.extend([tuple(signal),signed])
        return hashlib.sha256(canonical(vector).encode()).hexdigest(),str(gross)

    def _new_operation(self,conn,intent,kind,request,predecessor=None,quote=None):
        operation_id=str(uuid.uuid4())
        text=canonical(request)
        conn.execute('INSERT INTO execution_operations VALUES(?,?,?,?,?,?,?,?,?,?)',
                     (operation_id,intent,kind,'SUBMITTING',predecessor,None,text,hashlib.sha256(text.encode()).hexdigest(),self.ledger.now().isoformat(),None))
        # Any write invalidates the previously reconciled account snapshot.
        conn.execute('UPDATE ledger_accounts SET checked_generation=-1 WHERE account=?',(self.account,))
        digest,_ = self._authorization(conn,intent,kind,request,quote)
        conn.execute('INSERT INTO dispatch_seals(op,digest,quote) VALUES(?,?,?)',
                     (operation_id,digest,canonical(quote)))
        return operation_id

    def create(self,intent_id,quote):
        self._enabled()
        with self.ledger.writer(self.account) as conn:
            row=conn.execute('SELECT * FROM order_intents WHERE id=?',(intent_id,)).fetchone()
            if not row or row['account']!=self.account: raise SafetyError('ACCOUNT_MISMATCH')
            previous=conn.execute("SELECT id FROM execution_operations WHERE intent_id=? AND kind='CREATE'",(intent_id,)).fetchone()
            if previous:return previous[0]
            self._ready(conn)
            self._market_ready()
            row=self.engine._claim(intent_id,quote,connection=conn)
            if row is None:raise SafetyError('INTENT_ALREADY_SUBMITTED')
            operation=self._new_operation(conn,intent_id,'CREATE',row,quote=quote)
        self._transmit(operation)
        return operation

    def cancel(self,intent_id):
        self._enabled()
        with self.ledger.writer(self.account) as conn:
            row=conn.execute('SELECT * FROM order_intents WHERE id=?',(intent_id,)).fetchone()
            if not row or row['account']!=self.account:raise SafetyError('ACCOUNT_MISMATCH')
            existing=conn.execute("SELECT id FROM execution_operations WHERE intent_id=? AND state IN ('SUBMITTING','UNKNOWN','ACKNOWLEDGED')",(intent_id,)).fetchone()
            if existing:return existing[0]
            if row['state'] not in {'ACCEPTED','PARTIALLY_FILLED'} or not row['broker_id']:raise SafetyError('CANCEL_NOT_ALLOWED')
            self._ready(conn)
            conn.execute("UPDATE order_intents SET state='CANCEL_PENDING' WHERE id=?",(intent_id,))
            operation=self._new_operation(conn,intent_id,'CANCEL',{'order_id':row['broker_id']},row['broker_id'])
        self._transmit(operation)
        return operation

    def modify(self,intent_id,price,quote,*,quantity=None):
        self._enabled()
        if quantity is not None:raise SafetyError('US_MODIFY_QUANTITY_NOT_SUPPORTED')
        if self.replacement_semantics not in {'INDEPENDENT','CARRY_FORWARD'} or not self.replacement_evidence:
            raise SafetyError('REPLACEMENT_CONTRACT_REQUIRED')
        self._market_ready()
        price=decimal(price)
        tick=Decimal('.01') if price>=1 else Decimal('.0001')
        if price%tick:raise SafetyError('INVALID_ORDER_INCREMENT')
        fresh(quote['timestamp'],self.ledger.now(),self.engine.limits.quote_age_seconds)
        with self.ledger.writer(self.account) as conn:
            row=conn.execute('SELECT * FROM order_intents WHERE id=?',(intent_id,)).fetchone()
            if not row or row['account']!=self.account:raise SafetyError('ACCOUNT_MISMATCH')
            self._ready(conn)
            account=conn.execute('SELECT * FROM broker_accounts WHERE account=?',(self.account,)).fetchone()
            if not account or account['stopped'] or not account['reconciled']:raise SafetyError('ACCOUNT_BLOCKED')
            fresh(account['snapshot_at'],self.ledger.now(),30)
            if row['state'] not in {'ACCEPTED','PARTIALLY_FILLED'}:raise SafetyError('MODIFY_NOT_ALLOWED')
            latest=conn.execute('SELECT max(s.signal_date) FROM live_signal_snapshots s JOIN signal_provenance p USING(signal_date) WHERE s.is_month_end=1').fetchone()[0]
            if row['signal_date']!=latest or conn.execute('SELECT 1 FROM signal_revisions WHERE signal_date=?',(row['signal_date'],)).fetchone():raise SafetyError('SIGNAL_REVIEW_REQUIRED')
            if quote['symbol']!=row['symbol'] or quote.get('currency')!='USD':raise SafetyError('QUOTE_MISMATCH')
            reference=decimal(quote['lastPrice'])
            if abs(price-reference)/reference>self.engine.limits.max_price_deviation:raise SafetyError('PRICE_DEVIATION')
            now=self.ledger.now(); day=now.tz_convert('America/New_York').tz_localize(None).normalize();cal=live_core.nyse_calendar()
            if not cal.is_session(day) or not cal.session_open(day)<=now<cal.session_close(day):raise SafetyError('OUTSIDE_REGULAR_SESSION')
            operation=self._new_operation(conn,intent_id,'MODIFY',{'order_id':row['broker_id'],'price':str(price),'semantics':self.replacement_semantics,'contract':self.replacement_evidence},row['broker_id'],quote)
        self._transmit(operation)
        return operation

    def _transmit(self,operation_id):
        # The write transaction is the dispatch linearization point. UNKNOWN is
        # durable before network I/O, so a crash or second worker cannot resend.
        with self.ledger.transaction() as conn:
            operation=conn.execute('SELECT x.*,o.account FROM execution_operations x JOIN order_intents o ON o.id=x.intent_id WHERE x.id=?',(operation_id,)).fetchone()
            if not operation or operation['account']!=self.account or operation['state']!='SUBMITTING':
                raise SafetyError('DISPATCH_NOT_AUTHORIZED')
            account=conn.execute('SELECT halted FROM ledger_accounts WHERE account=?',(self.account,)).fetchone()
            broker=conn.execute('SELECT stopped FROM broker_accounts WHERE account=?',(self.account,)).fetchone()
            seal=conn.execute('SELECT * FROM dispatch_seals WHERE op=?',(operation_id,)).fetchone()
            try:
                self._enabled()
                if (not seal or seal['aborted'] or not account or not broker
                        or hashlib.sha256(operation['request'].encode()).hexdigest()!=operation['request_hash']):
                    raise SafetyError('DISPATCH_NOT_AUTHORIZED')
                if operation['kind']!='CANCEL':
                    self._market_ready()
                digest,gross=self._authorization(conn,operation['intent_id'],operation['kind'],
                                           json.loads(operation['request']),json.loads(seal['quote']))
                if digest!=seal['digest']:
                    raise SafetyError('STALE_DISPATCH')
                day=self.ledger.now().tz_convert('America/New_York').date().isoformat()
                witness.check(conn,self.account,self.journal_path,reserve=(operation,day,gross))
            except (SafetyError, KeyError, TypeError, ValueError, ArithmeticError):
                conn.execute("UPDATE execution_operations SET state='REJECTED' WHERE id=?",(operation_id,))
                conn.execute('UPDATE dispatch_seals SET aborted=1 WHERE op=?',(operation_id,))
                conn.execute('UPDATE ledger_accounts SET halted=1,checked_generation=-1 WHERE account=?',(self.account,))
                return
            conn.execute("UPDATE execution_operations SET state='UNKNOWN' WHERE id=? AND state='SUBMITTING'",(operation_id,))
            operation=dict(operation)
        request=json.loads(operation['request'])
        try:
            if operation['kind']=='CREATE':order_id=self.client.submit(request)
            elif operation['kind']=='CANCEL':order_id=self.client.cancel(request['order_id'])
            else:order_id=self.client.modify(request['order_id'],request['price'])
            if not isinstance(order_id,str) or not order_id:raise SafetyError('INVALID_ORDER_RESPONSE')
            self._ack(operation_id,order_id)
        except Exception:
            with self.ledger.transaction() as conn:
                conn.execute("UPDATE execution_operations SET state='UNKNOWN' WHERE id=? AND state='SUBMITTING'",(operation_id,))
                if operation['kind']=='CREATE':conn.execute("UPDATE order_intents SET state='UNKNOWN' WHERE id=? AND state='SUBMITTING'",(operation['intent_id'],))
                conn.execute('UPDATE ledger_accounts SET halted=1,checked_generation=-1 WHERE account=?',(self.account,))
            # Broker errors may contain secrets. Never persist their text.

    def _ack(self,operation_id,order_id,evidence=None):
        with self.ledger.writer(self.account) as conn:
            op=conn.execute('SELECT x.* FROM execution_operations x JOIN order_intents i ON i.id=x.intent_id WHERE x.id=? AND i.account=?',(operation_id,self.account)).fetchone()
            if not op or op['state'] != 'UNKNOWN':
                raise SafetyError('INVALID_ACK_STATE')
            if evidence:
                if op['state']!='UNKNOWN' or not conn.execute('INSERT OR IGNORE INTO receipt_use VALUES(?,?)',(evidence,operation_id)).rowcount:
                    raise SafetyError('RECEIPT_REUSED')
            if op['response_id'] and op['response_id']!=order_id:raise SafetyError('RESPONSE_ID_CONFLICT')
            role='OPERATION' if op['kind']=='CANCEL' else 'TRADE'
            conn.execute('INSERT OR IGNORE INTO execution_links VALUES(?,?,?,?,?)',(self.account,order_id,op['intent_id'],operation_id,role))
            link=conn.execute('SELECT * FROM execution_links WHERE account=? AND order_id=?',(self.account,order_id)).fetchone()
            if link['operation_id']!=operation_id:raise SafetyError('ORDER_LINK_CONFLICT')
            conn.execute("UPDATE execution_operations SET response_id=?,state='ACKNOWLEDGED',evidence=? WHERE id=?",(order_id,evidence,operation_id))
            if op['kind']=='CREATE':conn.execute("UPDATE order_intents SET broker_id=?,state='ACCEPTED' WHERE id=?",(order_id,op['intent_id']))
        op=self.operation(operation_id); request=json.loads(op['request'])
        self.ledger.bind(self.account,order_id,role=role,parent=op['predecessor'],
                         semantics=request.get('semantics') if op['kind']=='MODIFY' else None,
                         evidence=request.get('contract') if op['kind']=='MODIFY' else None)

    def ingest(self,row,source='REST',expected_generation=None):
        order_id=row['orderId']
        with self.ledger.writer(self.account,expected_generation) as conn:
            if expected_generation is not None:
                owner=conn.execute('SELECT generation FROM stream_state WHERE account=?',(self.account,)).fetchone()
                if not owner or owner['generation']!=expected_generation:raise SafetyError('STREAM_LEASE_LOST')
            link=conn.execute('SELECT * FROM execution_links WHERE account=? AND order_id=?',(self.account,order_id)).fetchone()
        if link:
            op=self.operation(link['operation_id'])
            # Crash between ACK storage and ledger relation binding is recoverable.
            request=json.loads(op['request'])
            with self.ledger.writer(self.account,expected_generation) as conn:
                bound=conn.execute('SELECT 1 FROM ledger_links WHERE account=? AND order_id=?',(self.account,order_id)).fetchone()
            if not bound:self.ledger.bind(self.account,order_id,role=link['role'],parent=op['predecessor'],semantics=request.get('semantics') if op['kind']=='MODIFY' else None,evidence=request.get('contract') if op['kind']=='MODIFY' else None,expected_generation=expected_generation)
        result=self.ledger.observe(self.account,row,source=source,expected_generation=expected_generation)
        if result not in {'APPLIED','DUPLICATE'}:return result
        if not link:return result
        status=row['status']; q=amounts(row)[0]
        with self.ledger.writer(self.account,expected_generation) as conn:
            if expected_generation is not None:
                owner=conn.execute('SELECT generation FROM stream_state WHERE account=?',(self.account,)).fetchone()
                if not owner or owner['generation']!=expected_generation:raise SafetyError('STREAM_LEASE_LOST')
            if result=='DUPLICATE' and conn.execute('SELECT 1 FROM ledger_issues WHERE account=? AND order_id=? AND resolved_at IS NULL',(self.account,order_id)).fetchone():
                return 'DISPUTED'
            intent=conn.execute('SELECT * FROM order_intents WHERE id=?',(link['intent_id'],)).fetchone()
            chain_quantity,_=self._chain_totals(conn,intent['id'])
            if chain_quantity>Decimal(intent['quantity']):
                self.ledger._issue(conn,self.account,order_id,'INTENT_OVERFILL')
            if op['kind']=='CREATE':conn.execute("UPDATE execution_operations SET state='CONFIRMED' WHERE id=?",(op['id'],))
            elif status in {'CANCEL_REJECTED','REPLACE_REJECTED'}:
                conn.execute("UPDATE execution_operations SET state='REJECTED' WHERE id=?",(op['id'],))
            elif op['kind']=='CANCEL' and status=='CANCELED':
                conn.execute("UPDATE execution_operations SET state='CONFIRMED' WHERE id=?",(op['id'],))
            elif op['kind']=='MODIFY' and status not in {'PENDING_REPLACE'}:
                conn.execute("UPDATE execution_operations SET state='CONFIRMED' WHERE id=?",(op['id'],))
                conn.execute('UPDATE order_intents SET broker_id=?,price=? WHERE id=?',(order_id,json.loads(op['request'])['price'],intent['id']))
            if link['role']=='TRADE' and (intent['broker_id']==order_id or (op['kind']=='MODIFY' and status!='REPLACE_REJECTED')):
                state={'PENDING':'ACCEPTED','PARTIAL_FILLED':'PARTIALLY_FILLED','FILLED':'FILLED','CANCELED':'CANCELED','REJECTED':'REJECTED','PENDING_CANCEL':'CANCEL_PENDING'}.get(status)
                # Read the merged projection, not an old out-of-order raw status.
                projected=conn.execute('SELECT payload FROM ledger_orders WHERE account=? AND order_id=?',(self.account,order_id)).fetchone()
                state={'PENDING':'ACCEPTED','PARTIAL_FILLED':'PARTIALLY_FILLED','FILLED':'FILLED','CANCELED':'CANCELED','REJECTED':'REJECTED','PENDING_CANCEL':'CANCEL_PENDING'}.get(json.loads(projected[0])['status'])
                if state:conn.execute('UPDATE order_intents SET state=? WHERE id=?',(state,intent['id']))
        return result

    def recover(self,operation_id,*,proof=None):
        """Never guesses a missing broker ID or re-sends POST. Receipt proof is audited."""
        op=self.operation(operation_id)
        if op['state']=='ABORTED':return 'ABORTED'
        with self.ledger.writer(self.account):
            pass
        if not op['response_id']:
            if not proof:return op['state']
            if (proof.get('kind')!='BROKER_RECEIPT' or proof.get('request_hash')!=op['request_hash']
                    or not proof.get('reference') or not proof.get('order_id')):
                raise SafetyError('VERIFIED_RECEIPT_REQUIRED')
            if (not self.offline or op['state']!='UNKNOWN' or op['kind']!='CREATE'
                    or op['predecessor'] is not None
                    or hashlib.sha256(op['request'].encode()).hexdigest()!=op['request_hash']
                    or not callable(getattr(self.client,'receipt_id',None))
                    or proof.get('account')!=self.account or proof.get('operation')!=operation_id
                    or proof.get('order_id')!=self.client.receipt_id(op['intent_id'])):
                raise SafetyError('RECEIPT_AUTHENTICITY_UNVERIFIED')
            verifier=getattr(self.client,'verify_receipt',None)
            if not callable(verifier) or verifier(proof,op,self.account) is not True:
                raise SafetyError('RECEIPT_AUTHENTICITY_UNVERIFIED')
            row=self.client.order(proof['order_id'])
            if row.get('orderId') != proof['order_id']:
                raise SafetyError('RECOVERY_ORDER_MISMATCH')
            intent=self.engine.get(op['intent_id'])
            if any(row[k]!=intent[k] for k in ('symbol','side','currency')):raise SafetyError('RECOVERY_ORDER_MISMATCH')
            if op['kind']=='CREATE' and (decimal(row['quantity'])!=decimal(intent['quantity']) or decimal(row['price'])!=decimal(intent['price'])):raise SafetyError('RECOVERY_ORDER_MISMATCH')
            self._ack(operation_id,proof['order_id'],hashlib.sha256(proof['reference'].encode()).hexdigest())
            op=self.operation(operation_id)
        # Always observe the predecessor, too: operation records aren't economic fills.
        if op['predecessor']:self.ingest(self.client.order(op['predecessor']))
        self.ingest(self.client.order(op['response_id']))
        if op['predecessor']:self.ingest(self.client.order(op['predecessor']))
        return self.operation(operation_id)['state']

    def reconcile(self,*,cash_evidence):
        scan_id = uuid.uuid4().hex
        with self.ledger.writer(self.account) as conn:
            conn.execute('INSERT OR REPLACE INTO scan_epoch VALUES(?,?)',(self.account,scan_id))
            conn.execute('UPDATE ledger_accounts SET checked_generation=-1 WHERE account=?',(self.account,))
            conn.execute('UPDATE broker_accounts SET reconciled=0 WHERE account=?',(self.account,))
            rx = conn.execute('SELECT last_rx FROM stream_state WHERE account=?',(self.account,)).fetchone()
            initial = conn.execute('SELECT generation FROM ledger_accounts WHERE account=?',(self.account,)).fetchone()[0]
        token = self.ledger.scan.set((scan_id, rx[0] if rx else None))
        try:
            return self._scan(cash_evidence, initial)
        finally:
            self.ledger.scan.reset(token)

    def _scan(self,cash_evidence,initial):
        started=self.ledger.now()
        if cash_evidence.get('account')!=self.account or cash_evidence.get('basis')!='SETTLED_AND_UNSETTLED':raise SafetyError('CASH_ACCOUNT_OR_BASIS_MISMATCH')
        if self.account not in {str(r['accountSeq']) for r in self.client.accounts()}:raise SafetyError('ACCOUNT_NOT_AUTHORIZED')
        opened=self.client.orders('OPEN');closed=self.client.orders('CLOSED')
        with self.ledger.writer(self.account) as conn:
            if initial != conn.execute('SELECT generation FROM ledger_accounts WHERE account=?',(self.account,)).fetchone()[0]:
                return False
        ids = [r['orderId'] for r in closed+opened]
        if len(ids) != len(set(ids)):
            raise SafetyError('INCONSISTENT_ORDER_SCAN')
        with self.ledger.transaction() as conn:
            known_ids = {row[0] for row in conn.execute(
                "SELECT order_id FROM ledger_orders WHERE account=?", (self.account,))}
        if not known_ids.issubset(ids):
            raise SafetyError('INCOMPLETE_ORDER_SCAN')
        for row in closed+opened:self.ingest(row)
        # Finish operations by querying linked IDs, including rejected cancel/replace records.
        with self.ledger.transaction() as conn:
            pending=conn.execute("SELECT x.id FROM execution_operations x JOIN order_intents o ON o.id=x.intent_id WHERE o.account=? AND x.state IN ('SUBMITTING','UNKNOWN','ACKNOWLEDGED')",(self.account,)).fetchall()
        for op in pending:self.recover(op[0])
        with self.ledger.writer(self.account) as conn:
            generation=conn.execute('SELECT generation FROM ledger_accounts WHERE account=?',(self.account,)).fetchone()[0]
        holdings=self.client.holdings()['items']
        actual={r['currency']+':'+r['symbol']:r['quantity'] for r in holdings}
        if len(actual)!=len(holdings):raise SafetyError('DUPLICATE_HOLDINGS')
        power=self.client.buying_power('USD');sellable={t:str(self.client.sellable(t)) for t in live_core.TRADE_TICKERS}
        # The API has no common cut token. Reject any observable change before publication.
        for status, before in (('OPEN', opened), ('CLOSED', closed)):
            after = self.client.orders(status)
            if sorted(map(canonical, before)) != sorted(map(canonical, after)):
                raise SafetyError('INCONSISTENT_ORDER_SCAN')
        fresh(started,self.ledger.now(),30)
        reservations = [dict(id=r['orderId'],symbol=r['symbol'],side=r['side'],limit=r['price'],
                             remaining=str(decimal(r['quantity'])-amounts(r)[0])) for r in opened]
        with self.ledger.writer(self.account) as conn:
            if generation != conn.execute('SELECT generation FROM ledger_accounts WHERE account=?',(self.account,)).fetchone()[0]:
                return False
            fresh(started,self.ledger.now(),30)
            cash_ok=self.ledger._reconcile_locked(conn,self.account,holdings=actual,settled=cash_evidence['settled'],unsettled=cash_evidence['unsettled'],observed_at=cash_evidence['observed_at'],source=cash_evidence['source'])
            pending=conn.execute("SELECT 1 FROM execution_operations x JOIN order_intents o ON o.id=x.intent_id WHERE o.account=? AND x.state IN ('SUBMITTING','UNKNOWN','ACKNOWLEDGED')",(self.account,)).fetchone()
            local={r[0] for r in conn.execute("SELECT broker_id FROM order_intents WHERE account=? AND state IN ('ACCEPTED','PARTIALLY_FILLED','CANCEL_PENDING')",(self.account,)) if r[0]}
            ok=cash_ok and not pending and local=={r['orderId'] for r in opened}
            conn.execute('UPDATE broker_accounts SET snapshot=?,snapshot_at=?,reconciled=? WHERE account=?',
                         (canonical({'buying_power':str(power),'sellable':sellable,'open':reservations,'nav':cash_evidence.get('nav')}),started.isoformat(),int(ok),self.account))
            if not ok:
                conn.execute('UPDATE broker_accounts SET stopped=1 WHERE account=?',(self.account,))
                conn.execute('UPDATE ledger_accounts SET halted=1,checked_generation=-1 WHERE account=?',(self.account,))
            return bool(ok)
