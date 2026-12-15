# 안전 계약 및 전이 명세

아래는 요구 계약이다. 구현 충족 판정은 architecture-audit 및 baseline 참조. a는 가명 계좌, k=(a,전략,결정 세션,종목,방향,승인된 분할 순번), g는 원장 세대, f는 소유권 epoch, b는 복원 epoch. 같은 의도의 새 UUID 발급 금지. W는 외부 모의 수신 로그. 모든 위반은 신규·정정 중지, 증거 불변 저장, 재대사 및 별도 명시 해제가 기본이다.

|ID|전제 → 형식적 사후조건|실패 조건 / 강제 지점|독립 oracle / 증빙 / 복구|
|---|---|---|---|
|INV-01|동일 k 경쟁 → count(W.CREATE[k])≤1|두 번째 권리 획득 / plan UNIQUE 및 dispatch CAS|별도 수신기 / 요청 지문·순번 / 양쪽 조회 후 수동 귀속|
|INV-02|ACK이고 체결 증거 없음 → ΔQ=Δcash=0|ACK 반영 / _ack, ingest|빈 장부 / 전후 잔고 / 체결 증거로 재생|
|INV-03|검증된 누계 C → apply(C,C)=apply(C), 정상 증가분=C−Cprev|중복 가산·REST 역행 무시 / observe|순열별 유리수 장부 / 이벤트 순번·disposition / 회귀 격리|
|INV-04|경제 체인 → Q=Σ(Cchild−certified_base), 취소행 기여 0|실체결 삭제·초과·부모 불명 / bind, ingest|브로커 확정 체인 / 전후 projection / 늦은 체결 보존 후 재구축|
|INV-05|동일 cut 모든 종목·통화 → H,S,U 각각 broker와 일치|누락 또는 차이 / reconcile publish|독립 명세서 / 차이표 / 증빙된 차액 전표만 추가|
|INV-06|구매력만 변경 → ΔS=0, 결제 x → ΔS=x, ΔU=−x|예정일 자동결제 / confirm_settlement|복식 장부 / 결제 확인 / 불명액 미결제 유지|
|INV-07|위험 증가 → ∀입력 0≤age≤TTL, 확정 세션 유효|누락·미래·만료 / freeze, claim, dispatch|별도 UTC 시계 / 원천·수신·판단 시각 / 재수집 및 재계획|
|INV-08|위험 증가 → READY∧owner(f,b)∧checked=g∧clean∧pending_other=∅|한 조건이라도 거짓 / dispatch 및 scan CAS|순수 전이 모델 / 세대 벡터 / lease 교체 후 전체 대사|
|INV-09|halt 이후 승인 전까지 항상 stopped|재시작만으로 해제 / claim, restore, release|외부 중지 기록 / 승인 이력 / 양쪽 중지 재설정|
|INV-10|결과 불명 → 추가 POST=0|만료·재시작 재송신 / transmit, recover|W와 receipt / 영속 op / 신뢰 가능한 증빙 전 격리|
|INV-11|intent→유일한 (입력 digest,버전,확정 UTC,목표,예산,cut)|연결 부재·변조 / copy_signals, plan, dispatch|독립 직렬화 / 서명 manifest / 새 검토판 발행|
|INV-12|주문 경계 → q∈양의 정수, p/tick∈양의 정수, 금액=정확한 십진 결과|float·반올림 암묵 발생 / 파싱, 예약, 원장|Fraction/정수 tick / 원문 정밀도 표 / 단위 계약 확정 전 차단|

H=기초+Σ부호수량+증권이동, S+U=기초총액+Σ(−부호×대금−수수료−세금)+외부순이동. 매수 부호 +1. USD/KRW 분리, FX는 두 다리와 비용 원자 반영. 합산 전 양자화 금지. 공식 단위 확정 전 허용오차 0, 단위 미확정 자체가 차단이다. 증빙 없는 감소는 절대 덮어쓰지 않는다.

## 분리된 상태 기계

- 의도 DRAFT→PLANNED→CLAIMED→LINKED→DONE 또는 REVIEW. DONE도 늦은 경제 사실 수용. 요청별 PREPARED→DISPATCHING→ACK→CONFIRMED 또는 UNKNOWN→증빙 대사. 현재 SUBMITTING은 구분 불가하므로 복구 시 UNKNOWN 취급.
- 브로커 주문 UNSEEN→PENDING→PARTIAL*→FILLED/CANCELED/REPLACED/REJECTED. 중간 관측 생략 허용, 종결 뒤 추가 사실은 조사. 체결 EMPTY→CUMULATIVE→CORRECTED(증빙 필수)와 비용 미확정→확정, 결제 pending→confirmed는 별도 축이다.
- 취소 OPEN→CANCEL_PENDING→취소 확인/거절/불명. 정정 OPEN→REPLACE_PENDING→부모 종결+자식 연결/거절/불명. 거절 시 원주문 재조회. ACK만으로 잔량·예약 해제 금지.
- 계좌 HALTED→RECONCILING→VERIFIED_HALTED→명시 승인 후 ACTIVE. 오류는 HALTED. 스트림 DISCONNECTED→CONNECTING→SUBSCRIBING→SYNCING→READY, gap은 즉시 중지 후 SYNCING 또는 DISCONNECTED. READY는 계좌 승인과 별개다.

## 장애 전이표

각 행의 금지 사항은 복구 완료 전까지 지속한다.

|주입 위치|허용 전이|금지 및 복구 조건|
|---|---|---|
|claim 전 종료 / 직후 종료|미커밋 rollback / PREPARED 격리|자동 재개 금지, 외부 로그와 송신 불가 증명|
|서버 접수 후 응답 유실 / ACK 저장 실패|DISPATCHING→UNKNOWN, 저장 불능이면 이전 in-flight 유지|재송신 금지, receipt와 브로커 조회 연결|
|ACK 후 bind 전 종료|ACK→검증된 관계 재생|체인 완성 전 신규 금지|
|동시 실행 / 90초 stale lease|한 CAS만 승리, 이전 f 폐기|구 소유자 쓰기 금지. 구 송신자 종료·외부 대사 전 인계 금지|
|부분체결 후 취소 중 추가 체결|누계 갱신 후 잔량만 종결|취소 ACK로 체결 지우기 금지, 원주문과 작업 ID 모두 조회|
|정정 후 늦은 부모 체결|부모·자식 증거 병합 또는 REVIEW|임의 차감 금지, 확정 귀속과 총수량 확인|
|WS 중복·역순 / REST 충돌|중복 무효, 낮은 WS 보존 후 재조회, REST 회귀 격리|높은 수량을 맹목적으로 정답 처리 금지, 비용 포함 확인|
|단절 중 체결 / overflow|HALTED→재구독→REST 전량+버퍼 drain+재확인|빈 queue만으로 READY 금지, 미검증 gap은 계속 중지|
|토큰 만료 / 429 / 점검·5xx|read 중단→제한된 재인증·backoff, 쓰기 불명 격리|TTL 경과 자료 재사용 금지, 정상 scan 재수행|
|DB lock / ENOSPC / commit 오류|송신 전 abort, 이후 UNKNOWN|DB 기록 불가 시 외부 감독자가 송신 차단. 무결성·op 확인 후 재시작|
|과거 백업 복원|새 b, 강제 HALTED|세대 되감기 금지, 외부 high-water 이후 전량 재생 및 독립 잔고 일치 필요|
|시세·신호·현금 만료 / 준비 후 변경|PREPARED→ABORTED, 이미 송신권 소비 시 UNKNOWN|동일 승인 재사용 금지, 새 cut과 재검토 필요|

## 선형화와 수동 대응

단일 송신자가 계좌별 직렬 큐에서 halt와 dispatch를 순서화한다. BEGIN IMMEDIATE에서 b,f,g,시장 hash,queue watermark,예약,TTL,중지와 op 상태를 CAS 후 커밋한다. 네트워크는 트랜잭션 밖에서 한 번만 수행한다. 커밋 이후 중지·패킷 유실·원격 수락은 원자화할 수 없다. 전송 전 감지 시 폐기, 경계가 불명확하면 in-flight로 보고 차단한다. 로컬 fencing은 이미 나간 요청을 취소하지 못한다. 다중 호스트 자동 승계 금지. 보장은 동일 영속 이력에서 의도별 전송권 최대 한 번이며 exactly-once 체결은 보장하지 않는다.

중지 중 자동 신규·정정 금지. 취소도 헤지 해소 등으로 위험이 증가할 수 있다. 별도 승인된 운영자만 공식 화면에서 소유 계좌·원주문 ID·최신 잔량·방향·기존 작업 부재와 위험 감소를 확인한다. 불확실하면 자동 요청 없이 증권사에 상태 확인. 수동 취소 후 추가 체결·최종 상태·예약·현금·보유량을 독립 재대사하고 조치 시각과 증빙 참조만 기록한다. 중지는 유지한다. 본 문서는 실행 승인이 아니다.
