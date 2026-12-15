# 독립 검증 계획

test-matrix.json은 목표 명세다. SPECIFIED는 일부 기존 테스트가 있어도 독립 oracle로 완성되지 않은 경우, BLOCKED는 외부 승인·증빙 대기다. 실제 결과는 baseline-results.json만 사용한다.

## 격리 및 재현

외부 checkout HEAD를 빈 임시 src에 git clone --local --no-hardlinks 하고 HEAD를 비교한다. 운영 파일 복사 금지. src에서 기존 venv의 python을 env -i로 실행한다. 자식 실행 검색 경로는 venv와 시스템 도구만, 임시 디렉터리·matplotlib 캐시는 격리 루트, pytest 플러그인 자동 로딩 해제. 환경 덤프 금지. OS에서 외부 DNS·egress 차단, loopback만 허용하는 별도 runner를 사용한다. 이번 sandbox는 loopback bind도 거부했다. 권한 우회나 실패 테스트 제외 금지. DB는 tmp_path 또는 임시 clone 내부만. 민감한 원문·HTTP body·계좌·토큰·환경값은 증빙 제외. fake transport 외 쓰기 불가. JUnit은 임시 분석 후 상태·개수·오류 분류만 보존.

```sh
python -m pytest -q --tb=no --disable-warnings --junitxml=../run.xml
python scripts/check_safety_mutations.py
python -m pytest -q tests/test_execution_ledger.py::test_1000_seeded_duplicate_reverse_sequences
python -m pytest -q tests/test_execution_crash_concurrency.py::test_100_rounds_four_processes_no_duplicate_orders
```

마지막 두 줄은 분리 재현용이다. 전체 suite 이후 별도 임시 복사본에서 baseline-results.json의 temporary_probe_source를 tests/test_probe.py로 복원하고 python -m pytest -q tests/test_probe.py --tb=short 실행. 원본 트리 변경 금지. test_halt는 기존 FakeToss fixture에서 중지 삽입만 한다. 기존 단언 1회→수정 후 0회, test_missing은 거부, test_revert는 dispute 요구. test_signal은 그대로 유지.

## 검증 계층

|단계|독립 방법 및 통과 관측|
|---|---|
|L0 정적·보안|T01,26 AST로 UI·daily에서 송신 함수 도달 금지, 하위 프로세스 egress와 파일 권한·로그 canary 검사|
|L1 단위|T02,04,17,19 경계표 전수, 비교 연산자 변이|
|L2 속성|T03,07,13,15,17 스케일·미래 prefix·중복 삽입·분할 결제 보존|
|L3 계약|T05,08–12,16 schema 고정, required 삭제·enum 추가·null·cursor 변이, 호환 안 되면 격리|
|L4 통합|T08,10,12,15,20 localhost HTTP/WS 독립 기록기와 임시 SQLite 비교|
|L5 모델|T07,13–14,18,20–21 순수 reducer와 매 전이별 상태·잔량·권한 비교|
|L6 장애|T08,11,21–26 시계 점프·heartbeat 지연·입출력 오류·권한 상실을 주입|
|L7 경쟁·복구|T01,18,22–25 실제 spawn 프로세스, fsync 후 강제 종료, 외부 W와 재시작 DB 비교|
|L8 재생|T03–06,14,16 빈티지와 수정 전후 스냅샷을 동일 가상시각으로 두 번 재생, digest 일치|
|L9 읽기|T27 별도 승인 후 전용 runner. 인증과 허용된 GET만, 쓰기 모듈·일반 CI와 분리|
|L10 Shadow|T28 독립 종가·실제 관측 대사. 송신기 미배포|
|L11 제한 거래|T29 별도 서면 범위·기간·한도·중단 담당자와 G8 전까지 실행 불가|

## 데이터와 검출력

- tests/reference/는 생산 모듈 import 금지. 세션 CSV(UTC open/close, 공휴일, 조기 종료, DST 전후), Decimal 원문, 관측·공표·수신·수정 UTC를 tests/fixtures/verification/에 합성한다. 외부 일정은 독립 거래소 공지와 대조 전 UNVERIFIED. 2024-11-29 18:00Z 종료 가정 fixture, 2024-03-08/11 개장 14:30/13:30Z, 휴장일 12/25를 포함한다. 정확히 종료 시 차단. 199/200행, 59/60/61시차, 2±0.0001, β 음·0·양, TTL −1ms/0/30s/30s+1ms, D+7/8 비교.
- 신호 oracle은 Fraction으로 200배 비교와 Σ(2j−59)Z 부호를 직접 계산한다. 결정 입력 정렬 순서, 해시 직렬화, 달력·빌드 버전 고정. 금전 oracle은 체결·현금 전표를 정수 최소단위로 독립 누적한다. 생산 balances, preview, rolling_slope, enum 매핑을 정답으로 호출 금지. 상태 oracle은 system-invariants 전이표를 별도 데이터로 관리한다.
- 과거 회귀 재현은 seed 20261027, 1000×8 WS 관측 및 4 workers×100 rounds 그대로. 최종 합만 비교하는 기존 한계 보완. 신규 검증은 ACK·부분·종결·중복·단절 5개 라벨 120순열 전수, 불법 전이도 차단 단언. 긴 경로는 seed 20261215+i, i=0..298, 각 32단계 균등 사건 선택 후 유효/무효 분기 모두 기록. 독립 시나리오당 결함 노출 확률 ≥1%라는 가정에서 1−.99^299≥95%. 실제 희귀 경쟁 보증 없음. 9568단계 비용 상한, 초과·미완은 BLOCKED. 경합은 2/4 worker에 claim 전후, dispatch 직전, ACK commit 전후, lease 교체 직후 barrier마다 두 승자 순서를 강제한다. sleep 의존 금지.
- 기존 10변이 외 halt 검사 제거, 세대 CAS 제거, 누락 시각 허용, 금액 반올림, receipt 소유자 제거, 재송신 허용을 독립 임시본에 한 개씩 적용. 원본 동일 노드 green 및 지정한 oracle 단언 실패만 kill. collection 오류·timeout 제외.
- 실패 기록은 SHA/fixture digest/seed+i/순번/가상 UTC/worker 순서/사전·사후 세대/허용 상태 코드와 W 횟수만. 동일 seed의 이벤트 배열 및 barrier 순서 고정, 최초 분기까지 prefix 축소, 불필요 이벤트 삭제 후 최소 trace를 회귀 fixture로 고정한다. 실계좌 원자료를 fixture로 쓰지 않는다.
