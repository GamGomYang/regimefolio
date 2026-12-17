# Phase Next 구현 결과 및 Astra 재감사 인계

**READY_FOR_INDEPENDENT_REAUDIT**. 이번 변경의 독립 반증을 시작할 수 있다. G0–G9는 모두 NO-GO다. 이전 phase-next 문서 6개와 원래 test-matrix-results.json은 수정 전 기록으로 유지했다. 현재 소스 해시, 수정 목록, 수집 노드, 29개 행, 변이별 실패 위치와 실행 결과는 [구현 증빙](phase-next-implementation.json)에 있다.

## 검증 경계

2026-12-17 KST. main 359afb63e31f63271577a47383397e37fdcd9804. 시작 시 추적 변경과 staging은 없고 이전 검토 파일 6개가 미추적 상태였다. 중첩 gitlink를 제외한 임시 복사본에 수정본을 전개했다. 운영 SQLite 접근, 외부 네트워크, 실제 계좌·인증·주문, T27–29를 수행하지 않았다. Python 3.14.6과 기존 고정 의존성 사용. 운영용 테이블을 생성하거나 마이그레이션하지 않았다.

|단계|실행 및 결과|
|---|---|
|기존 HEAD|이전 독립 재현 230 passed, 두 변이군 10/10 및 15/15|
|전략 RED|test_phase_strategy 초기 9건 중 6건 실패. 판본 API 부재 1건을 포함한다. 인터페이스 부재는 변이 검출로 세지 않았다.|
|전략 GREEN|전략·시장·안전 회귀 45건 통과 후 거래 단계 시작|
|거래 RED|test_phase_execution 초기 6건 중 5건 실패. 별도 임의 보정 1건과 엔진·일일 백업 2건도 실패 확인|
|거래 GREEN|집중 시험 82건 통과 후 추가 경계 시험과 백업 수정. 최종 전체 시험에서 모두 재검증|
|최종 회귀|262 passed, 36.74초, 실패·오류·skip 0. 4개 프로세스 100회와 강제 종료 4개 경계 포함. compileall 통과|
|변이|기존 10/10, 후속 15/15, 신규 13/13. 원본 선행 실행 후 개별 임시 복사본 JUnit의 지정 노드와 실패 종류·표식을 확인했다. 전체 변이 커버리지는 미측정|
|T01|기존 연결 39개만 남긴 축소본, 단일 누락, 중복, skip, 소스 불일치 각각 거부. 이전 출력 파일도 보존됨|

## 수정 내용과 반증할 조건

1. T02·03. signal_math.py는 인덱스 중복·역순과 관측 중간 결측을 차단한다. 근접 경계에서 SMA와 회귀를 유리수로 재계산한다. 1e-12는 재계산 선택 기준으로만 사용한다. 원래 지수의 첫 양수 수준을 공통 배율로 사용한다. 독립 모델은 정수 가중치와 교차곱 부호를 사용한다. seed 0의 동일 경로와 미세 양수, 59·60·61행을 다시 확인한다. 이 검증은 모든 입력의 부동소수점 오차 한계를 증명하지 않는다.
2. T04·05. fetch_data와 vintages가 관측일, 값, 공표·수신 시각, 해시를 별도 보존한다. 원시 공표 시각이 누락된 자료는 as-of 조회에서 제외한다. freeze_signals는 현재 최신 거래일만 확정하고 기존 입력 변경을 기록한다. 과거 replay가 필요한 시험에서는 실제로 각 합성 월말의 시계와 가용 입력을 재생했다. Shadow는 다음 거래일 개장 전 확인된 신호만 허용하며 합성 종가 판본은 해당 세션 폐장 +15분까지로 제한했다. 실제 수집기의 기존 호출은 원천 공표 시각을 제공하지 않는다. 증빙이 없는 신규 입력 또는 과거 이력은 보류되고 daily_job이 실패할 수 있다. 연구용 기본 load_market와 과거 백테스트에는 최신 수정값이 들어갈 수 있으므로 실제 빈티지 성과 인증에 사용하지 않는다.
3. T06. 월별 50대50 재조정 정책을 유지했다. 조정 직전 평가비중과 목표비중의 L1 차이로 비용을 계산한다. 10bp 반례에서 1498.5에서 0.4995를 차감한다. 일별 고정 비중과 수량 유지 모델의 차이는 의도된 가정이다. 이는 소수 수량과 수정종가를 쓰는 합성 평가다.
4. T22. 관리자 승인 제공자가 계좌, 작업, 원장 세대, 스트림 세대와 최대 90초 만료를 결합해야 한다. 일반 스트림 소유자는 관리 작업을 할 수 없다. 보정 요청은 주문과 입력 해시도 결합한다. 승인 제공자가 없는 기본 경로는 입출금·결제·재구축·보정을 차단한다. 합성 fixture에만 제공자를 연결했다. 실제 관리 권한 발급과 인증 인프라는 미구현이다.
5. T24. broker/witness.py가 오프라인 전송 전 별도 SQLite에 소비 이력을 먼저 남긴다. 내부 원장 커밋 실패 시 불일치로 차단한다. CLI·엔진·일일 백업은 임시 파일 격리 후 게시한다. 복원본의 명시적인 restore_epoch는 일치하는 외부 기록을 요구하고 원본 세대를 폐기한다. 복구 후에도 중지·재대사 상태가 유지된다. 두 파일의 동시 롤백, 위조나 로컬 파일 유실까지 견디는 원격 불변 저널은 아니다. 새 세대는 과거 원본의 TradingService 쓰기를 차단하지만 별도 저수준 SQLite 접근에 대한 OS 권한 통제는 별개다.
6. T13·19. replacement_cuts에 귀속 기준을 고정한다. 부모의 경제량 변경은 보존하면서 PARENT_CUT_CHANGED로 격리한다. 2→3주와 수수료 1의 합성 계약은 자식 순증 3주를 포함해 6주와 −601로 표시하고 complete=False로 둔다. 잔액·결제·원장 재구축·주문 체인이 같은 기준을 쓴다. 정정은 기존 체결액과 비용, 잔여 지정가·비용 여유분, 당일 총 전송 이력을 재검사한다. 상태표는 ACK, 부분 체결, 취소 대기, 취소, 체결, 거절, 응답 유실, 정정을 포함한 선택 경로다. 모든 상태 순열·장애 조합을 증명하지 않았다.

## Astra 실행 절차

변경분을 포함하는 별도 로컬 Git 복사본에서 실행한다. HEAD만 복사하면 미커밋 구현이 빠진다. 기존 감사 자료가 있는 원본에서 생성기를 실행하면 과거 매트릭스 파일이 덮어써지므로 복사본을 사용한다.

```sh
.venv/bin/python -m pytest -q tests/test_phase_strategy.py tests/test_phase_execution.py --tb=short
.venv/bin/python -m pytest -q tests --tb=no --junitxml=../completed.xml
.venv/bin/python scripts/build_verification_matrix.py --junit ../completed.xml
.venv/bin/python scripts/check_safety_mutations.py
.venv/bin/python scripts/check_verification_mutations.py
.venv/bin/python scripts/check_phase_next_mutations.py
.venv/bin/python -m compileall -q broker scripts tests *.py
git diff --check
```

RED 재현은 기준 HEAD의 임시 복사본에 새 테스트 두 파일과 tests/reference/strategy.py를 넣고 evidence.initial_red에 기록된 노드를 실행한다. 당시 T06에는 새 판본 fixture를 추가하기 전이었으므로 원본 비용 반례는 기존 phase-next-evidence.json의 probe를 사용한다. 신규 변이는 수정본에서 독립 실행한다. 검증기는 수집 집합과 보고서의 소스 해시를 대조하지만 JUnit 서명이나 실행자 인증을 제공하지 않는다.

## 잔여 판정

T02–06 및 T24는 NOT_IMPLEMENTED에서 BLOCKED로 변경됐다. 나머지 기존 상태는 유지한다. 생성기는 연결된 부분 시험을 모두 BLOCKED로 두며 전체 25개 BLOCKED, 4개 NOT_IMPLEMENTED다. T10·11·14·26은 해당 매트릭스의 독립 증빙이 여전히 부족하다.

G0은 독립 재실행과 증빙 출처, G1은 실제 빈티지·달력 근거, G2는 공식 계약, G3–5는 실제 귀속·복구·저널 검증, G6은 관리 권한과 파일 보호, G7–9는 선행 인증·승인이 부족하다. 요청 귀속, 안정적인 거래 식별자, REST 공통 시점, 결제 잔액, 단절 재전달, 정정·취소 귀속은 EXTERNAL_BLOCKER로 유지한다. 실제 주문 차단을 해제하지 않는다.
