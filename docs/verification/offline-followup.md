# 독립 재감사 후 오프라인 수정 결과

2026-12-17 KST. main 1b151d90a34b1b8bff1f5347026149af4c99f9a8 위에 기존 미커밋 SOL 변경과 이번 수정을 포함했다. 별도 작업 복사본과 임시 SQLite, 합성 응답, 로컬 루프백을 사용했다. 실계좌 접근과 실제 전송은 없었다. 이전 감사 결과와 구현 증빙은 당시 기록으로 보존한다.

## 재현

저장소 복사본에서 아래 순서로 실행한다. JUnit은 임시 상위 디렉터리에 생성한다.

```sh
.venv/bin/python -m pytest -q tests --tb=short --disable-warnings --junitxml=../final.xml
.venv/bin/python scripts/check_safety_mutations.py
.venv/bin/python scripts/check_verification_mutations.py
.venv/bin/python scripts/build_verification_matrix.py --junit ../final.xml
.venv/bin/python -m compileall -q broker scripts tests
git diff --check
```

전체 230 passed, 31.77초. 4프로세스 100회와 강제 종료 4개 경계 포함. 기존 10/10, 후속 15/15 변이 검출. 컴파일과 공백 검사 통과. 첫 실행의 루프백 바인드 권한 오류는 직접 pytest 실행으로 해소했다. 소유권 교체 후 이전 세대로 enable을 시도하던 통합 fixture는 새 소유자를 명시했다. 기존 assertion을 유지했다.

## P0별 적용 범위

|대상|수정과 반례|남은 제한|
|---|---|---|
|T01|mutation_runner에서 원본 선행 실행, JUnit 지정 노드와 실패 원인 확인. 외부 계좌 조회 spy, 독립 SQLite 관찰자, 유효 payload 수신 로그 사용. 매트릭스 29행 39개 노드 연결. T25 한 노드의 누락·skip·중복 보고서 모두 갱신 거부|선택한 변이에 한정. 보고서의 출처나 전체 테스트 수집 완전성은 별도 검증 필요|
|T25|reconcile 시작 시 승인 무효화와 scan_id 교체. 계좌 세대와 수신 표식 확인 후 현금·스냅샷 동시 게시. 중첩 대사, 조회 중 체결, 수신 표식 변경 시험|외부 REST 페이지 간 동일 시점 보장은 미확인|
|T22|Ledger.writer가 쓰기 진입과 커밋 직전 소유자와 90초 만료 경계 검사. 수신 즉시 SYNCING. stream 기록이 있으면 관리성 원장 쓰기 차단|별도 관리자 권한 및 복구 세대 발급은 미구현. 중지·장애 기록은 안전 방향의 별도 쓰기. 모든 writer·장애 조합 검증은 남음|
|T07·17|Fraction 목표 수량, 지정가별 예약 비용, 미결제 채무, 매도 가능량, 반대 방향과 호가 단위 검사. 예산 202에서 예약 105와 신규 100 거부|실행 경로는 단일 USD 종목 합성 평가만 지원. 실제 수수료·결제·다중 종목 평가 증빙 필요|
|T18·19|plan_signal 및 plan_cut으로 최초 계획 고정. 정정은 최신 대사 잔량으로 재산출. 전송 직전 승인 해시 재비교. 신규·정정 각 검사 제거 변이 검출|기존 계획에 자동 소급 승인 없음. 시세는 준비 시점 입력의 만료를 검사하며 외부 최신값 교체 감지는 미검증. 전송권 소비와 외부 수신 사이 원자성 보장 없음|
|T20·21|미송신은 ABORTED로 표시하고 소비 후 응답 불명은 UNKNOWN 유지. 합성 CREATE에서 계좌·작업·요청 해시·주문 식별자·증빙 중복 검사|ABORTED는 저장 상태 REJECTED와 별도 표식 조합. 자동 재계획 없음. 실제 영수증 인증, 정정·취소 자동 복구 차단|
|T13|주문별 Fraction 모델로 대금·비용·세금·미결제·결제·환전·분쟁 대조. 과거 수수료 재등장은 저널 DUPLICATE를 유지하면서 미해결 이슈를 기록하고 대사 차단|정정 부모 귀속, 전체 상태 전이, 수정 증빙 출처 독립 인증은 미완료|

## 운영 판정

추가 오프라인 구현 필요. 모든 운영 Gate NO-GO. TradingService의 명시적 offline과 가짜 클라이언트만 사용했다. 기본 Toss HTTP 전송은 인증 외 쓰기를 차단한다. 주입형 테스트 클라이언트는 신뢰하는 테스트 코드이며 임의 Python 코드에 대한 격리 경계가 아니다. 운영 DB에 새 테이블을 적용하지 않았다.

다음 순서는 remaining-work-plan.md의 T02–06 전략 독립 시험, T22·24 관리 권한 및 복원 세대 검증, T19 정정 한도와 T13 체인 상태표, 나머지 미충족 항목이다. 실제 증빙과 별도 승인이 필요한 T27–29는 진행하지 않는다.
