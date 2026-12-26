# 작은 변경 단위별 재검증 순서

이 문서는 205개 시험 기준의 과거 계획입니다. 최신 구현 및 작업 순서는 [현재 검증 상태](current-status.md)를 참고하세요.

상태는 독립 oracle과 명세 전체 기준이다. A는 합성 데이터로 지금 구현, B는 외부 계약/증빙 확보 전 차단, C는 별도 승인 실환경 전용이다. A+B는 합성 경로와 외부 인증을 분리한다. 모든 완료 조건은 해당 회귀와 반례 반전, 기존 205개 유지가 전제다. 실행 순서는 아래 P0 후 미충족 행 순서다. 실제 쓰기 및 계좌 접근은 이 계획의 허용 범위 밖이다.

## 우선 수정

1. T01 scripts/check_verification_mutations.py recovery-owner의 SQL 인자 수를 보존하고 tests/test_verification_p0.py에 조회 spy를 둔다. 원본 조회 0, 변이 조회 1로 검출. 두 runner에서 지정 노드와 실패 위치·종류를 확인한다. 수동 거래 변이는 실패 후 독립 연결의 잔액, opt-in은 유효한 합성 payload와 fake 수신 0으로 판정한다.
2. T25 broker/execution.py reconcile 시작 때 scan_id 증가와 승인 폐기를 함께 커밋한다. 조회는 트랜잭션 밖, 최종 checked와 snapshot은 scan_id·lease·g·watermark 일치 조건으로 한 번에 게시한다. stale_scan에서 B만 성공, fill_scan은 False. 구 scan 게시 허용 변이를 추가한다.
3. T22 broker/stream.py _message 및 session에서 owner와 만료를 전달한다. Ledger.observe/bind와 TradingService.ingest/recover/_ack의 각 커밋에 같은 소유권 조건을 둔다. movement/confirm_settlement는 별도 관리 권한과 epoch를 요구한다. 만료 직전·정각·직후 및 교체 전후 writer별 별도 변이로 구 writer commit 0을 확인한다.
4. T07/T17 broker/target_guard.py allowed_delta에서 signed net 대신 주문별 방향·잔량·지정가·예약 비용, 매도가능량과 결제가능액을 확인한다. 반대 대기, 미확정 통화·수수료·가격 정밀도는 거부한다. 순수 계산과 증빙 검증을 분리한다. 미결 매수 105와 신규 100의 예산 202 반례는 거부한다.
5. T07/T18/T19 Engine.plan, TradingService.create/modify에 동일한 증빙 digest를 요구한다. 승인 벡터는 계좌·의도·잔량·신호 hash·quote expiry·scan_id·g·lease·예약·미결집합을 포함한다. _transmit 소비 직전에 원자 비교하고 adapter 직접 호출은 내부 단일 소비 권리 없으면 거부한다. fake CREATE/MODIFY 각각 guard 미호출, 현금 0, 한 필드 변경 변이를 검출한다. 실제 증빙 공급 전 운영 권리 발급은 금지한다.
6. T20/T21 미송신과 소비 후 불명을 구별한다. recover의 verifier는 승인된 출처만 구성하고 receipt의 소유자·종류·부모·hash·고유 참조를 검증한다. two_ops의 미송신 취소는 복구 대상에서 제외한다. 신뢰할 증빙이 없으면 자동 연결 0. 사용자의 임의 문자열로 상태 해제 불가.
7. T13 tests/reference/order_model.py에 주문별 (q,대금,비용,세금,출처,상태,분쟁) 순수 reducer를 추가한다. 매 전이마다 동일 digest보다 현재 경제량의 회귀 판정을 우선한다. 수량 증가 중 대금 감소·수수료 재등장에 별도 변이를 둔다. 기존 수정 증빙 경로와 충돌은 새 독립 시험으로 드러낸다.

## 최소 독립 oracle

생산 fixture 변환과 계산 함수를 호출하지 않는다. 원시 합성 이벤트에서 라벨별 두 투영을 만든다. 상태표는 ACK·부분·취소대기·추가체결·거절·정정·종결을 순서별로 허용/금지하고 경제 장부는 매수 +q, 매도 −q, 현금 −방향×대금−비용−세금으로 계산한다. 결제 x는 S+x, U−x, FX 양 통화는 동시에 기록한다. 취소 작업 자체의 경제량은 0, 이월 기준은 검증된 부모 cut에 고정한다. 누락 시 분쟁 유지. 목표는 Fraction으로 floor(NAV×w/p)−보유−확정 순미결을 계산하고 역방향 미결은 별도 차단한다. 가짜 수신 로그·독립 statement·상태표를 매 단계 대조한다.

## T01–T29 작업표

|ID|판정|범위|수정 지점 또는 시험 대상|독립 완료 조건|
|---|---|---|---|---|
|T01|PARTIALLY_VERIFIED|A|scripts/build_verification_matrix.py module|JUnit에서 수집·원인 자동 연결, 미실행 fixture 주입 시 green 0|
|T02|NOT_IMPLEMENTED|A|live_core.signal_details|199/200 경계와 4국면 Fraction 표 일치|
|T03|NOT_IMPLEMENTED|A|backtest.rolling_slope|정수 교차곱 부호와 scale/prefix 불변|
|T04|PARTIALLY_VERIFIED|A|live_core.freeze_signals|독립 UTC 달력과 늦은 수신 시 소급 0|
|T05|PARTIALLY_VERIFIED|A+B|fetch_data.upsert_fred_series|두 공표본 as-of 대조, 원천 시각 없으면 보류|
|T06|NOT_IMPLEMENTED|A|live_core.rebuild_shadow_and_benchmark|가격 2배 후 반감 NAV 1.125/1, 재설정 회전율 1/3|
|T07|CONTRADICTED|A+B|broker/target_guard.allowed_delta + broker/execution.create,modify|독립 원장 cut 없는 fake send 0, 반대 미결·실제 예약가·매도가능 적용|
|T08|PARTIALLY_VERIFIED|A+B|broker/toss._auth|두 프로세스 단일 epoch, 폐기 시 신규 0|
|T09|CONTRADICTED|A|broker/toss.prices|요청 심볼 집합·시간·enum 단독 변이 모두 차단|
|T10|PARTIALLY_VERIFIED|A+B|broker/toss.orders|OPEN→CLOSED 이동 중 cut 불일치 시 publish 0|
|T11|PARTIALLY_VERIFIED|A+B|broker/execution.recover|599/600/601초 외부 기록기 합계 1|
|T12|PARTIALLY_VERIFIED|A+B|broker/stream._message|1.2.3 고정, 추가 필드·미지 이벤트·gap을 독립 parser와 비교|
|T13|CONTRADICTED|A|broker/ledger.observe|누계 벡터 전체 비교 후 digest, 모순 시 dispute=1|
|T14|PARTIALLY_VERIFIED|A+B|broker/ledger._balances|2+3=5 또는 이월 3, 근거 없으면 차단|
|T15|PARTIALLY_VERIFIED|A+B|broker/ledger.reconcile|양 통화 복식장부 잔차 0, 미결제 포함 30초+1ms 거부|
|T16|PARTIALLY_VERIFIED|A+B|broker/transactions.collect,cash_movements|미래 결제·분할 fixture에서 임의 연결 0|
|T17|CONTRADICTED|A|safety.decimal + broker/target_guard.allowed_delta|Fraction 경계, float·과정 반올림 거부|
|T18|CONTRADICTED|A|broker/execution._transmit|동일 sealed vector 소비 전 변경 시 W=0|
|T19|CONTRADICTED|A|broker/execution.modify|D+8·잔량·가격 누적 한도·신규 체결 각각 재검사|
|T20|PARTIALLY_VERIFIED|A+B|broker/execution.cancel|미송신 ABORTED 구분, 2+1 체결 보존, 재시도 0|
|T21|CONTRADICTED|A+B|broker/execution.recover,_ack|인증된 소유자·요청·부모·증빙 일회성 없으면 UNKNOWN|
|T22|CONTRADICTED|A|broker/stream._claim + broker/ledger.transaction|만료 전후 두 소유자 교대, 구 writer commit 0|
|T23|PARTIALLY_VERIFIED|A|tests/test_execution_crash_concurrency.create_child|추가 두 경계 kill 후 W≤1 및 관계 복구|
|T24|PARTIALLY_VERIFIED|A|execution_cli.backup|복원 epoch와 외부 journal 불일치 시 release 0|
|T25|CONTRADICTED|A|broker/execution.reconcile|단일 scan CAS, 구 snapshot 게시 0|
|T26|PARTIALLY_VERIFIED|A|broker/security.private_database + tests/conftest|자식 DNS canary 및 중단 백업 사용 0|
|T27|BLOCKED|C|verification_live/read_only 별도 설계|승인 후 2개 cut 독립 명세 일치|
|T28|BLOCKED|C|verification_live/shadow 별도 설계|승인 후 최소 두 월말 변경·유지 잔차 0|
|T29|BLOCKED|C|운영 심사 전용|서면 범위 및 독립 증빙 전 허용량 0|

B에서 필요한 근거는 공통 시각의 결제·미결제 절대잔액과 예약 정의, 정정 누계 귀속 및 지연 체결·비용 확정 규칙, 누락 없는 조회 범위, 서명 영수증 또는 요청과 주문을 연결하는 공식 증명이다. 공급 불가 항목은 해당 자동화 차단을 유지한다. C 진입은 G0–6 증빙과 사용자 별도 승인이 모두 필요하다.
