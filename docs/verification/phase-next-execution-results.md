# 거래 안전성 검토

**OFFLINE_IMPLEMENTATION_INCOMPLETE.** 운영 경로 변경이나 실제 주문·계좌 접근 없이 임시 SQLite와 합성 원장 관찰로 범위를 제한했다. 실제 전송 금지 장치는 broker/toss.py 35, 229–231에 남아 있다.

## T13과 T19가 공유하는 문제

chain 실험에서 부모 누적 2주, 정정 자식 누적 5주와 이월 기준 2주를 사용했다. 이후 부모의 수수료를 0에서 1로 변경하고 체결량을 2에서 3으로 변경했다. 두 번 모두 APPLIED, 미해결 이슈 0, complete=True였다. 보유 5주와 미결제 −500이 변하지 않았다.

broker/ledger.py observe 295–300은 최초 부모 상태를 저장한다. _balances 414–427은 현재 부모 상태로 차감 기준을 덮어쓴다. broker/execution.py ingest 339–351도 현재 부모 수량을 사용한다. 부모 증가가 자식 기여 감소로 상쇄된다. **합성 고정 이월 계약**이라면 부모 3 + 자식 순증 3 = 6주, 미결제 −601이다. 실제 귀속이 미확정이면 6주로 자동 보정하지 말고 분쟁과 거래 중지가 필요하다. 동일 증빙이 자식에 포함된 경우와 별도 체결인 경우를 분리해야 한다.

- T13. tests/reference/order_model.py에 주문별 경제량과 별도 상태표를 둔다. ACK와 취소 기록 경제량 0, PARTIAL_FILL→CANCEL_PENDING→추가 체결→CANCELED는 경제량 유지, FILLED 이후 과거 이벤트로 감소 금지, REJECTED에서 임의 체결 생성 금지, UNKNOWN 자동 재전송 0을 요구한다. 매 단계에서 양 통화 결제·미결제, 수량·대금·비용·세금, 분쟁을 대조한다. 부모 고정 기준을 최신값으로 바꾸는 변이를 검출한다.
- T19. broker/execution.py modify 218–252는 원 수량×새 가격으로 한도를 계산하지만 _authorization 154–174는 미결 잔량으로 목표 수량을 검사한다. 전체 수량을 쓰면 과잉 차단도 가능하다. 현재 일일 합계가 과거 정정 가격 이력을 증명하지 못한다. 한도 초과 송신은 이번에 재현하지 않았다. 승인된 체결 누계와 잔여 예약을 분리하고 체결 대금 + 새 잔여 수량×지정가 + 최대 비용을 한도와 비교한다. 일일 총 제출 한도는 별도 불변 이력에서 계산한다. 5주 중 2주 체결, 정정 준비 후 1주 추가, 부모 누락, 결제 현금·매도가능량 부족 각각에서 이전 송신권 소비 0을 요구한다. 잔량 검사 및 generation 재비교 삭제 변이.

## T22와 T24

restore 실험에서 stream 행이 없으면 동일한 합성 입금 작업이 APPLIED, DISCONNECTED 행이 있으면 STREAM_LEASE_LOST였다. broker/ledger.py writer 119–143의 admin 플래그는 독립적인 권한 증명이 아니다. 테스트 계좌에 대한 초기 입력 동작이며 무단 실계좌 접근을 입증하지 않는다.

- T22. 관리자 작업은 계좌·목적·epoch·만료를 가진 별도 권한으로 제한한다. 최초 bootstrap과 운영 중 변경을 분리한다. observe, bind, movement, confirm_settlement, rebuild_projection, ingest, _ack와 대사 게시 각각에서 만료 직전·정각·직후 및 승계 후 구 writer의 경제적 변경 0을 검증한다. 중단만 강화하는 쓰기를 별도로 두고 권한 검사 삭제 변이를 추가한다.
- T24. execution_cli.backup 50–63으로 생성한 복사본은 halted=1, checked_generation=−1이다. 확인된 epoch 테이블은 scan_epoch뿐이다. 주문 전 백업, 외부 합성 수신 기록, UNKNOWN 이후 과거 DB로 복원하는 전체 재전송 실험은 미실행이다. 별도 저장소에 계좌별 단조 epoch와 의도 해시, 소비 기록을 두고 복원 DB 단독으로 해제할 수 없도록 한다. 누락·후퇴·불일치마다 격리, 새 epoch와 대사 증명 전 송신 0, 기존 의도 수신 합계 최대 1. 외부 기록 대조 제거 변이.

인증 가능한 요청 귀속, 안정적 거래 ID, REST 공통 시점, 절대 결제 및 미결제 잔액, WS 단절 재전달, 정정·취소 경제량 귀속은 EXTERNAL_BLOCKER다. 이는 실환경 자동화 제한이며 합성 재현을 미룰 이유는 없다.

## 공통 증거

시작 main 359afb63e31f63271577a47383397e37fdcd9804, 작업 트리와 인덱스 깨끗함. 변경은 phase-next 문서 4개와 JSON 2개뿐이다. 기준선 재현 명령은 [baseline](phase-next-baseline.md), 전체 노드와 T01–T29 전후 판정 및 반례 원문은 [evidence](phase-next-evidence.json), 변이별 위치와 실패 조건은 [mutation-results](phase-next-mutation-results.json), G0–G9 근거와 Astra 작업은 [handoff](phase-next-handoff.md)에 있다. 추가 반례는 수정 전 관찰이다. 수정 후 GREEN과 신규 변이 검출은 미실행이다.
