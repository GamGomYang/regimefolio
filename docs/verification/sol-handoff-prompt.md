# SOL에 전달할 작업 지시

GamGomYang/regimefolio 외부 main의 기준 SHA 165dc7ea3fe72e3c08fa1cf2f930de06b0b931f8에서 fail-closed 검증을 구현하라. 현재 NO-GO다. 미추적 중첩 checkout을 사용하지 마라. 시작 시 git 상태와 기준 차이를 기록하고 사용자 변경을 보존하라. docs/verification의 baseline-results.json, architecture-audit.md, api-contract-audit.md, system-invariants.md, test-strategy.md, test-matrix.json, certification-gates.md, sol-implementation-plan.md를 입력 계약으로 사용하라. 차이가 있으면 안전한 차단을 유지하고 차이를 보고하라.

범위는 S0–6 오프라인이다. 실제 조회·주문·취소·정정·운영 활성화·쓰기 플래그·운영 DB 접근 및 키·계좌·환경값·토큰 출력/저장 금지. 외부 네트워크 차단, localhost fake만 허용, 깨끗한 임시 복사본과 임시 DB 사용. 공개 명세는 검증된 고정본만 사용하고 미확인 동작은 구현하지 마라. 외부 승인 없는 L9–11 실행 금지. 전략 최적화와 광범위한 재작성 금지.

1. 188개 중 169 통과, 19 bind 차단을 독립 재현하라. seed 20261027 1000회, 4프로세스 100회 및 강제종료, 기존 변이 10개를 확인하라. 실패와 환경 차단을 분리하라.
2. baseline의 결함 관찰 probe를 안전 기대값으로 바꿔 먼저 실패를 확인하라. 중지 후 가짜 submit 0회, REST 2→5→2 회귀 조사, null 시각 차단, 잘못된 계좌 영수증 거부, 부분 scan 재사용 금지가 우선이다.
3. S0→S2 및 S1→S3→S4→S5→S6 순서로 T01–26을 구현하라. 생산 코드에 의존하지 않는 Fraction 신호·복식 장부·순수 전이 모델과 별도 wire 기록기를 사용하라. G2 원본과 증빙이 없으면 해당 기능을 계속 차단하라. 거래내역과 현금 절대잔액을 구분하라. 세대 CAS와 외부 송신 사이의 잔여 위험을 명시하고 불명 요청을 재송신하지 마라.
4. 작업별 최소 변경, 독립 시험, 회귀, 롤백 검증 순서를 지켜라. 절대 운영 DB를 되돌리지 마라. T27–29는 별도 승인 대기 명세만 유지하라. 모든 필수 조건의 AND로 판정하며 미확인 항목은 NO-GO다.
5. 결과물로 수정 파일 및 함수 위치, 실행 명령·버전·seed·개수, 최초 실패 trace, 변이 원인, INV→T→G→S 판정표, 미해결 증빙과 복구 절차를 제공하라. 보안값을 포함하지 마라. 테스트 통과를 운용 승인으로 선언하지 마라.
