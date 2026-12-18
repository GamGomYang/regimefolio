# 공개 시장 데이터 관측 증빙

관측 CLI는 전용 SQLite를 사용한다. 입력 경로의 application_id가 전용 형식과 일치해야 기존 파일을 열 수 있다. 계좌·주문·스케줄 호출은 없다. 새 아카이브는 권한 0600으로 생성한다. CLI의 collect는 공개 원천에 GET 요청을 보내고 로컬 아카이브에 기록한다.

```sh
.venv/bin/python observe_market.py collect --db results/observations.db --source fred
.venv/bin/python observe_market.py collect --db results/observations.db --source fred-page
.venv/bin/python observe_market.py collect --db results/observations.db --source yahoo
.venv/bin/python observe_market.py collect --db results/observations.db --source sharadar --symbol SPY
.venv/bin/python observe_market.py collect --db results/observations.db --source mirror --version 05fee83dc091e75cd27d03bd813432298246c4a9
.venv/bin/python observe_market.py verify --db results/observations.db
.venv/bin/python observe_market.py compare --db results/observations.db --day 2025-03-31 --symbol SPY
.venv/bin/python observe_market.py report --db results/observations.db --day 2025-03-31
.venv/bin/python observe_market.py forward --db results/observations.db --source yahoo
```

Yahoo는 symbol을 생략하면 10종을 각각 요청한다. 이미 성공한 종목의 원본은 다음 요청이 실패해도 보존한다. report는 관측일별 JSON을 출력한다. request_seconds는 요청 시간, storage_seconds는 수신 후 저장 간격, received_seconds_after_close는 거래일 폐장과 수신의 차이다. 과거 날짜를 오늘 취득한 경우 마지막 값은 자료의 나이를 포함한다.

|저장 단위|필드 및 의미|
|---|---|
|payload|raw_payload 원본 바이트 및 SHA-256. 동일 바이트 한 벌을 보존한다.|
|edition|source, symbol, observation_date, 정규화한 값, source_version, source_published_at, evidence_type을 경제적 판본 ID에 결합한다.|
|member|응답과 요청 문맥·파서 버전에 해당하는 batch에서 읽은 판본들의 집합이다.|
|receipt|매 요청의 request_started_at, received_at, persisted_at, available_at, 원본 SHA-256, URL, collector_version을 보존한다. 재수집에도 독립 행을 만든다.|

UTC 시계를 요청 전과 응답 본문 수신 후에 각각 읽는다. 원본과 판본의 커밋이 성공한 후 저장 시계를 읽어 영수증을 쓴다. available_at은 이 저장 확인 시각이다. 조회에는 커밋된 영수증이 필요하다. 중간 종료로 남은 원본만으로는 이용 가능해지지 않는다. 이 시각들은 로컬 관측값이며 DB 외부 서명이나 원격 시각 공증을 제공하지 않는다.

verify는 SQLite 무결성, 외래키, 시각 순서, SHA-256, 판본 해시 및 응답 재파싱 결과와 멤버 집합을 검사한다. 재수집 반례는 A→A→B→A에서 경제적 판본 2개·수집 이벤트 4개, 같은 바이트의 별도 공급자 판본 2개, 기존 엄격 모드 신호 및 revision 불변을 포함한다.

실측은 results/forward-public-observations.db에 보존했다. 이 환경에서는 일반 Python 요청의 DNS가 제한되어 허용된 공개 curl GET으로 내려받고 동일 capture 함수에 전달했다. 요청 직전과 다운로드 완료 확인 후 로컬 시계로 구간을 기록했다. 인터프리터 기동 시간이 포함되므로 이 구간으로 네트워크 지연만을 추정할 수 없다. 시장 적시 관측의 증거로 승격하지 않았다.
