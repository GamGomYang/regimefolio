# 독립 재감사 · 2026-12-17 KST

**추가 오프라인 구현 필요. G0–G9 NO-GO.** 205개 회귀 테스트는 통과했다. 현금 0에서 신규 주문이 가짜 송신기에 도달했고 뒤늦게 완료된 대사가 최신 구매력을 덮어썼다. 실제 인증·계좌·주문·운영 DB 접근은 없었다.

## 검증 범위

외부 main HEAD 1b151d90a34b1b8bff1f5347026149af4c99f9a8. 이전 165dc7e 이후 HEAD에는 감사 문서가 포함되며 SOL 변경은 미커밋이다. index 비어 있음. 수정 6개(+75/−16), 미추적 파일 12개. 세 차례의 경계는 git 이력으로 분리 불가. 하위 regimefolio는 160000 gitlink로 제외했다. 로컬 clone에 미커밋 파일을 덧씌우고 원본 87개 일반 파일과 바이트 일치를 확인했다. 파일별 변경 해시와 실행 명령, 재현 가능한 두 임시 테스트 본문은 [JSON](independent-reaudit-results.json)에 수록했다. 재현 시 같은 작업본의 **임시 복사본에서만** 원본 suite 실행 후 probe_sources를 경로대로 복원한다. 가짜 브로커·임시 SQLite만 사용한다.

- 제한 환경에서 185 통과, 11 실패, 9 오류. 승인된 venv 명령으로 localhost 허용 후 tests/ 205 통과(27.80초). 별도 crash 모듈 5 통과. tests/test_execution_crash_concurrency.py:72 이후 4작업자×100개 DB에서 ID별 POST 1회, 전체 100회. 실제 각 worker의 동시 진입까지 강제하지 않는다. before_dispatch, before_send, after_remote, after_ack의 수신 횟수는 0,0,1,1. after_remote는 HTTP 응답을 읽은 뒤 service에 돌려주기 전 종료다. after_ack는 bind 진입 시점이다. 미소비 SUBMITTING과 소비 후 UNKNOWN 구분은 타당하다. 프로세스 종료가 디스크 유실을 검증하지는 않는다.
- compileall과 두 git diff 검사 성공. 미추적 파일은 git diff 범위 밖이다. 독립 프로브 최종 24+4 통과는 관찰한 동작의 재현을 뜻한다. 초기 21개 중 두 가설은 기각했다. 초정밀 NAV는 합산 불일치로 거부됐고 A,B 요청에 A,A 응답은 집합 검사가 거부했다. 과거 감사의 중복 심볼 우려를 정정한다. 가격 정밀도와 null 시각을 따로 시험했다. 기존 assertion은 변경하지 않았다.
- 기존 docs/verification 12개 자료와 현재 코드를 대조했다. implementation-evidence의 197은 중간 기록이다. scripts/build_verification_matrix.py 모듈 본문은 상태 목록과 205 통과 문자열을 하드코딩한다. 이번 JUnit과 모든 기재 노드가 일치했지만 생성기 자체는 실패를 감지하지 않는다. test-matrix-results의 BLOCKED는 부분 증거와 외부 의존성을 섞으며 NOT_IMPLEMENTED도 관련 시험이 있는 경우가 있다. JSON의 reported와 verdict는 각각 원판정과 명세 전체에 대한 독립 판정이다. CONTRADICTED는 요구 조건에 대한 반례이며 SOL이 GO를 주장했다는 의미가 아니다. T13의 좁은 2→5→2는 통과, 확장된 경제적 회귀 기준으로 반례 판정했다.

## 1. Target Guard 및 전송 권한 · T07/17–20

broker/target_guard.py:11 allowed_delta의 생산 호출부는 없다. execution_cli.py:110–134 → Engine.plan:157 → TradingService.create:104 또는 modify:132 → _transmit:168 → TossClient.submit:246/modify:277. 두 경로 모두 guard를 요구하지 않는다. CLI는 쓰기 기본 차단과 기존 service 검사를 유지한다. 저수준 메서드는 쓰기 허용 객체에서 독립 호출 가능하다. tests/test_execution_service.py:test_write_adapter_payloads_and_single_attempt가 모의 transport로 이를 입증한다. Engine.submit:250의 simulation 제한은 별개다.

|독립 probe|기대와 실제 관찰|
|---|---|
|cash, no_proof|증빙 자체 누락은 차단. 합성 전액 출금 후 결제 USD 0, 구매력 10000, 현금 대사 성공. 2×100 매수에 비용 포함 201 필요하지만 CREATE 1회. NAV·공통 cut·증빙 진위 강제 없음|
|round|200 / (100+10⁻²⁸)의 정확한 floor는 1, 계산 결과 2. 비표준 가격 입력의 순수 delta 문제이며 유효 호가로 실제 2주 전송을 입증하지 않는다|
|pending, drift|목표 2·보유 2·대기 매수 1에서 매도 1 허용. 200→201 가격 변화에 floor 1→0, 매도가능 0 필드를 무시하고 매도 허용. 단순 반대 방향은 거부|
|reserve|가용 202, 기존 매수 지정가 105·신규 100, 비용 .005 적용 시 206.025 필요. 현재가 100으로 두 건을 평가해 201로 허용. 추가 limit_prices와 sellable은 입력 계약에 없어서 무시된다|
|dispatch|claim 뒤 소비 전 clock +60초, 체결, SYNCING, reconciled=0, 수정 신호 각각 CREATE 1회. 다른 체결 후 MODIFY도 1회. halt만 0회, 미송신도 UNKNOWN. late_halt는 소비 후 fake submit 진입 시 중지해 1회, 선형화 이후 경계다|
|partial, partial_modify|부분체결 뒤 동일 CREATE는 기존 op 반환, 재전송 0. 재대사 후 기존 의도로 MODIFY 가능. 최신 목표와 잔량의 결합 증명 없음|

시간·상태 변화는 결정적 함수 경계 삽입이다. clock은 ledger 시계만 이동했다. 중지 외 일부 전이는 개별 조건 검사를 분리하려고 DB에 직접 주입했다. 임의 SQL 변경이 정상 CLI에서 가능하다는 주장은 하지 않는다. 실제 제어는 _transmit:171–181에서 소유 계좌, SUBMITTING, halted/stopped를 확인하고 UNKNOWN을 먼저 커밋한다. 승인 당시 예약·시세·미결 집합·입력 hash·g·lease를 소비 시점과 결합하지 않는다. 이미 송신된 패킷의 철회는 보장할 수 없다.

## 2. 쓰기 소유권과 대사 · T22/25

|writer와 위치|트랜잭션 및 독립 결과|
|---|---|
|broker/stream.py _claim:43, _state:54, _message:63|선점 시 90초 검사, 상태 변경은 generation 비교. ws에서 120초 경과 후 B 선점 전 A 이벤트 반영. buffer에서 프레임 둘 사이 B 선점 후 A의 둘째 이벤트는 거부. 실제 소켓 backlog 경합은 모사|
|broker/execution.py ingest:211, ledger.py observe:188, bind:274|초기 조회·bind·observe·최종 상태가 분리됨. 토큰을 넘기면 각각 일부 쓰기에서 세대 비교하나 만료 자체는 보지 않는다. ws에서 B 선점 뒤 무토큰 REST 관측 허용|
|execution.py recover:262, _ack:196|소유 계좌 확인은 있으나 lease 없음. ACK 링크와 bind가 별도 커밋. recovery에서 B 선점 뒤 구 서비스가 복구 가능|
|ledger.py movement:295, confirm_settlement:328|독립 트랜잭션에서 g 증가·checked 무효화. writer에서 B 선점 뒤 무토큰 bind·입금·결제 반영. 관리 작업 자체의 위법성을 뜻하지 않는다. 별도 관리자 권한과 공통 epoch 부재가 문제|
|execution.py reconcile:285, ledger.py reconcile:431|기존 승인 무효화 후 외부 조회, 현금 게시와 broker snapshot 게시가 서로 다른 트랜잭션. scan에서 holdings 도중 B 선점 후 A가 reconciled=1과 checked=g 게시. halt는 유지|
|fill_scan, stale_scan|현금 게시 후 신규 체결이 들어와도 reconcile=True. ledger.ready가 차단해 직접 전송은 미입증. 더 강한 반례는 A 구매력 조회 중 B scan 10000 완료 후 A 20000 반환. 이전 값 20000이 최종 게시되고 _ready 통과. 단일 스레드 중첩 호출로 동일한 완료 순서를 강제|

## 3. UNKNOWN 신뢰 경계 · T21

operation:68은 계좌를 결합한다. recover:262는 ID가 없을 때 요청 해시와 verifier의 True를 요구한다. production TossClient에는 해당 검증기가 없고 CLI에서 가짜 구현을 선택하는 경로를 찾지 못했다. 따라서 ID 미확정은 UNKNOWN 유지가 맞다. 이미 ACK ID가 있으면 직접 조회하며 receipt 분기를 건너뛴다.

recovery에서 다른 계좌 표기와 무관한 같은 조건 주문을 True 주입으로 연결해 CONFIRMED. 틀린 해시는 거부, 같은 op 재조회는 추가 송신 없음. collision은 같은 계좌 내 기존 주문 링크 재사용을 차단했다. two_ops는 같은 reference를 다른 요청 해시로 재사용해 미송신 취소를 무관한 CANCELED 행으로 CONFIRMED 처리했다. 원주문은 PENDING이었다. 검증기 주입 권한이 있는 코드에서의 반례다. 외부 사용자 JSON만으로 운영 인증 우회가 입증된 것은 아니다. FakeToss.verify_receipt는 합성 ID 규칙을 신뢰하고 proof의 별도 계좌·서명은 검증하지 않는다.

공개 [REST 1.2.32](https://openapi.tossinvest.com/openapi-docs/latest/openapi.json) 원본 해시가 SOL 기록과 일치했고 [AsyncAPI 1.2.3](https://openapi.tossinvest.com/openapi-docs/latest/asyncapi.json)도 확보했다. 원본 미확보 사유는 해소됐다. 일반 Order에 clientOrderId가 없고 Transaction에는 주문 ID와 안정적인 거래 ID가 없다. WS realtime-order는 세션 단위 보장이며 단절 구간 재전달이 없고 filledAt이 제외된다. [FAQ](https://openapi.tossinvest.com/openapi-docs/faq.md)의 10분 멱등성은 유실 주문에 대한 장기 귀속 증명이 아니다. 인증된 조회는 해당 주문의 존재와 상태를 보여준다. 사용자 reference, 로컬 hash와 경제조건 일치는 최초 요청과의 인과관계를 보장하지 않는다.

## 4. 독립 모델 및 변이

tests/reference/order_model.py apply는 생산 import 없는 Fraction 누계 모델이다. tests/test_reference_model.py는 seed 20261215, 32건, 단일 매수·단가 100·수수료 0에서 보유량 한 항목만 비교한다. amount·fee·cash·disputed·observe 결과는 대조하지 않는다. cost에서 수량 1→2와 대금 100→10을 모두 APPLIED 처리해 미결제 −10. fee에서 동일 수량 수수료 1→2→1이 DUPLICATE로 끝나 issue 0. 독립 모델은 둘 다 dispute를 요구한다. 경제 사실 보존과 비용 정정 승인은 별개다. 공통 fixture의 단가·수량 관계가 이 차이를 숨긴다. 매도·다중 주문·역순 출처별 정책·취소·정정·결제·FX·목표량 비교는 없다.

두 변이 스크립트를 runpy로 실행하고 subprocess.run 반환값에서 실패 원인을 관찰했다. 원본 테스트는 모두 통과했다. 10/10 + 8/8은 스크립트 출력이다. 15개는 의도한 단언과 일치, manual-transaction은 savepoint 유실, write-opt-in은 후속 ACCOUNT_MISMATCH로 간접 검출했다. recovery-owner는 조건의 placeholder를 삭제하고 두 인자를 남겨 SQL ProgrammingError가 났다. 임시본에서 바인딩 수를 유지하는 AND ? IS NOT NULL로 대체하니 외부 계좌의 fake order 조회까지 도달해 KeyError가 났다. calls는 조회를 기록하지 않으므로 별도 조회 spy가 필요하다. 구문·import 실패는 관찰되지 않았다. 두 스크립트의 exit 1 및 failed 문자열 기준은 잘못된 런타임 실패를 구별하지 못한다. 중복 제출과 단일 소비는 각각 simulation과 service, 시세와 계획 만료는 다른 입력을 측정한다. 같은 안전 목표를 공유하므로 독립 방어 18개로 합산할 수 없다. 미측정 경계는 [잔여 작업](remaining-work-plan.md)에 정리했다.
