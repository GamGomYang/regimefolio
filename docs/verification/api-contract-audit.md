# G2 계약 감사 · PARTIALLY_VERIFIED / NO-GO

2026-12-15 09:00–09:03 UTC 조회. [공식 인덱스](https://developers.tossinvest.com/llms.txt) 재확인. [REST JSON](https://openapi.tossinvest.com/openapi-docs/latest/openapi.json) 웹 렌더링 13,630행, OpenAPI 3.1.0 info.version **1.2.32** VERIFIED. [AsyncAPI JSON](https://openapi.tossinvest.com/openapi-docs/latest/asyncapi.json) 직접 열기 및 재시도 실패 BLOCKED. 아래 WS는 [연결 가이드](https://developers.tossinvest.com/docs/connection), [주문 이벤트](https://developers.tossinvest.com/docs/order-event) 수준이다. 로컬 curl DNS 실패, 웹 도구는 발췌문만 반환. 두 원본 SHA-256, 최신 Async 버전, 전체 구조 diff는 BLOCKED. 발췌문 해시는 사용하지 않았다.

docs/toss-api-contract.md의 이전 기록 REST 1.2.24 SHA-256 7e753c21dc4b938d8f9610ce3efd6542783018977cb030e39db5a006f5b59d40, WS 1.2.2는 재검증하지 못했다. 아래 차이는 이전 문서·코드 대비다. 최초 도입 버전은 미확정. 재검증은 공개 JSON만 무인증 GET, 다운로드 UTC·최종 URL·바이트 길이·원본 SHA-256·info.version 기록 후 구본 해시 일치 확인. paths/operations/security/required/enum/null/단위/에러/채널·서술 의미까지 diff, 참조 해석 실패 또는 미검토 차이는 차단. 실계좌 호출 없음.

|항목 및 근거|현재 구현과 결론|검증|
|---|---|---|
|[OAuth](https://developers.tossinvest.com/docs/auth), [FAQ](https://openapi.tossinvest.com/openapi-docs/faq.md) form client_credentials, Bearer expires_in, 재발급 시 직전 토큰 폐기|broker/toss.py _auth:95 만료 60초 전, 잠금은 객체 단위. CLI와 WS 독립 발급 충돌. 계정별 단일 발급자와 메모리 공유, 로컬 epoch 갱신 시 재동기화|T08|
|REST 5000·5071 accounts, holdings. 계좌별 헤더 X-Tossinvest-Account|_get:109/accounts:120 숫자 식별자 목록. 목록 접근은 쓰기 권한 증명 불가. read_model.sync 보유 중복 차단. 비거래 계좌·권한 취소·통화별 단위 확인 필요|T09,27|
|[시세](https://developers.tossinvest.com/docs/market-data) lastPrice/timestamp. FAQ는 마지막 갱신과 무거래 구분 한계 설명|prices:126 시각 파싱과 신선도 분리. 동일 심볼 중복·null·시계 오차 차단 필요. lastPrice는 체결 보장 가격 아님|T09,18|
|buying-power, sellable-quantity|buying_power:148/sellable:159. 한도와 보유·결제액 별개. 통화별 예약 반영 시점 및 동시 스냅샷 UNVERIFIED|T15,19|
|REST 12503–7 및 FAQ 주문 생성 키 선택 최대 36자, 동일 키·본문 10분, 처리 중 409, 변경 충돌 422, 이후 신규 가능|submit:246 UUID 및 응답 echo 대조. 범위 경계에서 재시도 금지. 일반 Order(13058 이하)의 역조회 키 보장 없음. 조건주문 응답(13575)과 구분|T11,21|
|REST 13027 이후, FAQ OPEN 전량 CLOSED 최대 100, 일부 앱 주문 제외|orders:194 커서·중복 검사, 1000페이지 상한. OPEN→CLOSED 이동과 타 채널 주문은 한 번의 스캔으로 완전성 보증 불가|T10|
|REST 13174–13265 누적 체결과 마지막 체결 시각, REPLACED/REJECTED 부분체결 가능|validate_order:169, Ledger.observe:188. 개별 fill 합성 금지. 취소·정정 cancel:267/modify:277 별도 ID 가정, 미국 수량 정정 차단 유지. 부모 귀속·비용 확정 시각 UNVERIFIED|T13–14,20|
|WS personal:order, 전체 교체 ACK, 텍스트 PING, 180초 무수신 종료, 계정 2연결, 연결 100구독, 초당 선언 5|stream.py:63–161 계좌·ACK 검사, 20초 ping, bounded drain 후 REST. WS filledAt·순서·재개점·누락 없음 가정 금지. 재접속만으로 중지 해제 금지|T12,22|
|429 Retry-After, 5xx, 401/403|_request:60 GET 최대 3회, 대기 1–10초 제한과 정수 변환. 긴 대기 절단·비정상 값·시간 예산 검사 필요. 인증/주문 POST 자동 재시도 없음 유지|T08,11|

## 현금 증빙이 가능한 범위

기존 문서의 거래내역 경로 미확인은 현재 그대로 적용할 수 없다. REST 5465–5556 **GET /api/v1/transactions** VERIFIED. 매매·입출금·환전·배당·이자·수수료·증권 입출고, 미결제 우선. KST 결제일 기준이므로 to=오늘이면 미래 결제 예정 건 누락. 상한 생략, 필터 고정, hasNext까지 불투명 cursor, 오류 시 부분 결과 폐기. 미국 주식은 주문별 합산이나 주문 ID 미제공, 국내는 결제 전후 분할 가능. 13419–13449 주식배당은 입고 가능. broker/toss.py 미지원. T16은 우선 별도 관찰 자료로만 수집한다. 시간·가격으로 연결하거나 주문 원장에 다시 더하지 않는다.

execution_cli.py stream의 파일 재독은 증빙 갱신이 아니다. Ledger.reconcile:417와 ready:436, TradingService.reconcile:263 모두 시간 제약이 있다. 원천 지연+수집+모든 페이지+검증+대기+시계 오차 상한 ≤30초를 송신 직전까지 증명해야 한다. 수동 파일은 지속 충족 근거 없음. 거래내역만으로 양 통화의 절대 기초잔액, 동시점 결제/미결제 잔고, 정정·세금·기업행동 완전성을 입증하지 못했다. 독립 잔액 공급원과 공통 cut이 없으면 G3/G7 BLOCKED. 파일 mtime 변경·시각 덮어쓰기·TTL 완화 금지.

## 토스증권 서면 확인 필요 · 모두 UNVERIFIED

1. 거래내역 안정 식별자·정정 tombstone·조회 보존기간·공통 기준시각·최대 지연과 통화별 확정/미결제 잔액 원천은 무엇인가? 분할·합병·배당세·외화 양쪽 다리는 어떻게 묶이는가?
2. 정정 전후 체결량·대금·수수료·세금은 독립인가 이월인가? 지연된 부모 체결 및 거절 레코드의 귀속, 수수료 확정·반올림 단위와 결제 변경 규칙은?
3. 멱등성 범위는 계좌/클라이언트 중 무엇이며 시작·만료 경계는? 응답 유실 시 키 기반 조회나 서명 영수증은 있는가? 취소·정정에도 별도 보장이 있는가?
4. WS 순번·gap 복구·토큰 교체 후 연결 동작, REST 페이지 일관성 및 모든 채널 미체결을 확인할 방법은? 읽기 전용 권한과 격리 시험 계정 제공 여부는?
