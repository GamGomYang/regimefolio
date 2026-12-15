# SOL 구현 순서

오프라인 개발 의존성과 운영 Gate 판정은 분리한다. S0 이후 P0 반례 T18,13,09,21,25를 먼저 red로 고정한다. S2·S1을 준비하고 S3→S4→S5→S6 순으로 통합한다. 계약 미확정 부분은 BLOCKED 반환과 합성 fixture까지만 진행한다. P2는 설계 전용이다.

|작업|의존|대상|인터페이스|시험 / 기대 및 완료 조건|
|---|---|---|---|---|
|S0 고정 기준선|없음|tests/conftest.py, scripts/check_safety_mutations.py, tests/reference|manifest(sha,fixture_digest,nodes) → 결과별 원인표. bind 불가 환경은 BLOCKED|T01 / 188개 기준 누락·실패·skip 0, 기존 10/10 원인 확인, 4×100 중복 0, seed 1000 최종값 일치|
|S1 전략|S0|fetch_data.py, live_core.py, backtest.py, research/, broker/engine.py|MarketCut(rows,available_utc,received_utc,calendar,build) → FrozenSignal(digest,confirmed_utc,weights). Plan(signal,cut,budget) → signed_delta|T02,T03,T04,T05,T06,T07 / 필수 세션 누락률 0%, 조기 결정 0, 4/4 국면·2회 replay 일치, 목표 차이 0|
|S2 계약|S0|broker/toss.py, stream.py, tests/contracts|validate(schema_digest,kind,payload) → typed snapshot 또는 QUARANTINE. TokenProvider 메모리 단일 소유|T08,T09,T10,T11,T12 / 원본 2/2 해시 고정, 중요 미확인 계약 0, fixture 불일치 0, 쓰기 재시도 0|
|S3 원장|S0, S2|broker/ledger.py, safety.py, execution_cli.py|apply_batch(expected_g,cut,events) → g+1 또는 전부 rollback. reconcile(cut,g) → proof|T13,T14,T15,T16,T17 / 종목·통화별 미설명 잔차 0, 누락 다리 0, 이중 반영 0, 모든 필수 증빙 ≤30초|
|S4 집행|S1–3|broker/engine.py, execution.py, execution_cli.py|prepare(k,proof) → op. authorize_once(op,vector) → 단일 소비 권리 또는 ABORT. recover(owner,op,receipt) → REVIEW/CONFIRMED|T18,T19,T20,T21 / 중복 신규·무승인·결과불명 재전송·만료 사용·계획 외 주문 각각 0|
|S5 복구|S3–4|broker/stream.py, execution.py, ledger.py, execution_cli.py|publish(scan,b,f,g,watermark) → CAS. restore(checkpoint,external_epoch) → HALTED|T22,T23,T24,T25 / 전이 위반·구세대 커밋 0, 로컬 오류 감지 즉시 다음 허가 0, 모의 정상화 후 30초 내 대사 또는 중지 유지|
|S6 보안|S0, S5|broker/security.py, broker_cli.py, scripts/check_secrets.py|sanitize(event) → allowlist record. stage_backup → verify → atomic publish|T26 / 노출·외부 패킷·부분 백업 사용 0, DB 0600, 신규 필수 변이 6/6 검출|
|S7 읽기|G0–6 + 승인|별도 verification_live/read_only.py|approved_read(scope,expiry) → 식별정보 없는 집계|T27 / 독립 2개 cut 이상, 필수 데이터 누락률 0%, 거래 요청 0, 전 구간 대사 ≤30초, 잔차 0|
|S8 그림자 운용|G7 + 승인|별도 verification_live/shadow.py|compare(frozen_plan,shadow,statement) → attribution|T28 / 최소 2개 월말 및 변경·유지 모두 관찰, 미설명 NAV·수량 차이 0, 승인 외 전송 0|
|S9 제한 운용|G8 + 별도 승인|별도 운영 검토서만|review(scope,limits,expiry,receipts) → 제한 판정|T29 / 승인 범위 이탈·계획과 실제 주문 필드 차이·미대사·미결 분쟁 0, 승인한 전이 전부 증빙|

## 구현 세부 계약

1. S0 기존 테스트와 독립 reference를 별도 import 트리로 나눈다. L9 이상은 pytest 수집 경로 밖에 둔다. 오류는 기밀 없는 고정 코드, unknown은 차단. 실행 시각·단조시계·달력과 fake transport를 명시 주입한다. 운영 구성에서 주입형 승인 경로를 허용하지 않는다.
2. S1 기존 백테스트 가정은 legacy로 보존. 저장 필드는 session, source_revision, published_at, received_at, normalized_decimal, calendar_digest, build_digest. canonical UTF-8 정렬 JSON, 금액 문자열, UTC 고정 정밀도, SHA-256. D 종료+15분과 모든 available_at 중 최댓값 이후 확정, E 실행창을 놓치면 이월 금지. 목표 수량 floor(승인된 순예산×w/검증된 지정가)에서 보유와 미결 순매수 예약 차감. 불명·반대 미결·타 통화·매도대금 선사용 차단. 수수료 상한 미확정 시 계획만 허용.
3. S2 요청/응답의 필수 필드와 symbol multiset, 통화, UTC, 유한 정밀도 검사. 미지 enum 격리. 안전한 단일 발급자 미구현 시 다중 client 운용 차단. 거래내역은 원장 직접 기록 금지. 변경 불명은 CONTRACT_UNVERIFIED.
4. S3 신규 append-only observation에 source, sequence, digest, effective_at, received_at, disposition 및 정정 참조. 현재 projection과 REST 회귀 검사 후 중복 판정. 누락·체인 충돌은 issue와 중지 원자 저장. cash proof, 열린 주문 집합, 구매력, sellable은 staging 후 일괄 게시. 부분 실패 즉시 기존 승인 폐기. 숫자 parser에 float 금지, Decimal Inexact/Overflow trap, tick과 정수량 검사. 외부 now 누락은 MISSING_TIME, 내부 clock.now만 기본 시각 허용.
5. S4 SQLite migration은 새 임시 DB에서만. intent_key UNIQUE, immutable plan_digest, op_id PK, UNIQUE CREATE(intent), state, request_digest, owner_ref, b/f/g, scan_id, watermark, expires_at, reservation을 보존한다. 기존 SUBMITTING은 REVIEW. 승인 CAS는 op와 소유자·중지·quote·장시간·신호·예약·계약을 한 트랜잭션에서 검증, rowcount=1 필수. 자기 PREPARED 예약만 제외하고 타 미결은 차단. 기존 checked_generation 무효화를 건너뛰지 말고 전용 proof를 봉인, 변경 시 취소. 송신자만 소비, 네트워크는 커밋 후 한 번. 수정에도 동일 게이트 적용. 영수증은 계좌 소유권을 조회 전에 검사하고 외부 서명·부모·종류·요청 digest를 대조한다. 검증 수단 없으면 REVIEW.
6. S5 heartbeat와 REST 작업 분리. 모든 writer가 복원 epoch 및 lease 검사, 수신 워터마크 변화 시 재검증. 스냅샷 신선도와 gap 증명 불가 시 SYNCING 유지. 외부 단조 checkpoint 부재 시 복원본 영구 HALTED. S6 임시 파일에 백업, 중지·무결성 확인 후 fsync 및 같은 파일시스템 원자 게시. 운영 계좌 식별값은 증빙에서 제외, 승인 전 실제 자료 마이그레이션 금지.
7. S7–9는 승인 범위·만료·중단 책임자 미확정이면 구현 실행 모두 보류. G9는 실행 지시서가 아니다.

## 변경 금지와 롤백

실계좌·운영 DB·자동실행 설정·쓰기 기본값·기존 차단 로직·전략 파라미터 변경 금지. 시험 제거·완화 금지. 단계별 별도 커밋으로 관리한다. S0–2는 fixture와 코드 쌍을 이전 버전으로 되돌리고 불명 계약은 계속 차단한다. S3–6 실패 시 송신자 중지, 신규 증거와 외부 high-water 보존, 임시본 폐기 후 구버전 읽기 전용 검사. 이력이 있는 DB 다운그레이드·오래된 복사본으로 재개 금지. S7 이후 승인 철회 시 격리 및 대사 보고 후 관련 Gate 재심사.
