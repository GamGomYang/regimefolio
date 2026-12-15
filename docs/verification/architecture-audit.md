# Regimefolio 독립 감사 · NO-GO

대상은 외부 main 165dc7ea3fe72e3c08fa1cf2f930de06b0b931f8. git status -sb 에 미추적 regimefolio/ (동일 HEAD) 존재. 외부 루트만 기준이다. git ls-files 기준 소스·테스트·연구·기존 문서와 스크립트를 조사했다. UI 이미지, 실제 데이터, 중첩 작업본, 배포 중 프로세스는 안전성 증거에서 제외했다. 정적 경로 검토와 실행 검증을 구분한다. 각 T 번호에서 test-matrix.json의 invariant_id, gate_id, task로 연결한다.

## 호출 및 신뢰 경계

- README 시작 절차와 scripts/macos → daily_job.run:25 → refresh_market → fetch_data.fetch_prices:36 (자동 수정) 및 fetch_fred_series:43 → upsert_prices:55/upsert_fred_series:69 (덮어쓰기) → 시장 SQLite. run:36–56 검증, freeze_signals, rebuild_shadow_and_benchmark, rebuild_live_nav, 결과 기록은 단계별 커밋이다. 중간 실패 후 마지막 SUCCESS의 동일 세대만 소비하도록 할 것. dashboard_app 및 views는 표시·수동 기록 경로다. 거래 송신은 daily_job에 없다.
- broker_cli.main → broker/read_model.sync:계좌 허가 → 보유·시세·구매력·매도가능·주문 → 별도 toss_readonly.db. preview는 예산 기반 정수 목표 추정이며 실행 승인 자료가 아니다. 사용자 제공 빈 계좌 성공은 단일 관측으로만 인정한다.
- execution_cli.copy_signals:32 → 실행 DB. main:85–135 → Engine.plan → TradingService.create/modify/cancel → TossClient. OrderStream.session → ingest/REST reconcile → Ledger → 주문 의도 갱신. engine.submit/recover/cancel:250/270/319는 simulation 전용. 실제 실행 경로와 테스트 범위를 혼동하지 않는다.
- 유지할 방어는 broker/toss.py:29–79 고정 호스트·redirect 거부·쓰기 기본 차단·GET만 재시도, engine._claim:197 장시간대·한도·선점, execution._new_operation:95 전송 전 영속화, ledger.transaction:115 원자성 및 ready:436 세대 검증, stream._state:54 소유권 조건, security.private_database:179 권한 및 최종 symlink 거부, execution_cli.backup:50 중지 복사본이다.

## 전략 기준과 차이

backtest.py:12–22,45–83 및 live_core.signal_details:157. 미국 세션 t의 수정 종가 P, r=P/Pprev−1. G=[200Pspy > Σ최근200 Pspy]. A=.5rXLE+(rXLI+rXLF+rXLB)/6, B=(rXLU+rXLV+rXLP)/3. Z=Π(1+A)/Π(1+B). β=Σ(j−29.5)Z_j/Σ(j−29.5)², j=0..59. I=[y>2]∧([y>y(t−60)]∨[β>0]), y는 % 단위. GI=11 XLE, 10 XLK, 01 XLU, 00 XLP/IEF 반반. 동률은 false. 결측은 판단 보류. 네 가지 합성 예만 VERIFIED, 기울기 근방·전 기간 결정성은 UNVERIFIED. T02–05.

- A1 HIGH T04–05. backtest.load_data:41 reindex 후 ffill은 비세션 발표를 버리며 live_core.load_market:153 as-of와 다르다. 금요일 이후 토요일 관측과 월요일 가격만 추가해 비교. month_end_dates:85는 마지막 유효 행을 사용하므로 마지막 세션을 빼면 조기 결정 가능. live_core:184–241은 XNYS 월말·종료+15분과 수정 해시를 쓰지만 관측일 ≤ D가 공표 시각을 보증하지 않는다. live_start가 과거면 뒤늦게 확정한 행도 Shadow에 소급 가능. history.to_json 기본 정밀도와 고정 live-v2만으로 입력 전체·빌드 식별이 불충분하다. research/alfred_vintage_backtest.py:23,61–88은 일자별 빈티지 비교, t5yie_scenarios.py:41–62는 지연 실험이다. [FRED 기준시점](https://fred.stlouisfed.org/docs/api/fred/realtime_period.html)과 실제 수신 UTC를 모두 보존. close+15분 이후에도 발표·수신 증거가 없으면 보류.
- A2 HIGH T06–07. D 월말, E 다음 세션. backtest.simulate:102는 E 종가 수익부터 새 w 적용, 매일 w 고정. apply_costs:124는 E에 (1+r)(1−cΣ|w−wprev|)−1, c 기본 .003. research/t5yie_scenarios.simulate_tradable:70은 E 종가 이후 새 수익, 여전히 고정 비중. live_core.rebuild_shadow_and_benchmark:300–338은 E 종가에 분수 수량 고정, 다음 E까지 드리프트. 같은 목표라도 50/50→2/3,1/3이면 실제 회전율 1/3이나 코드 비용 0. XLP만 2배 후 반감하면 고정 1.125, 수량 보유 1. 실거래는 지정가·부분체결·미체결, E 종가 보장이 없다. 원가격×실수량+통화별 현금·미결제, 배당·세금·FX·분할을 한 번씩 적용하고 수정주가에 배당을 중복 가산하지 않는다. 차이 귀속은 동일 시작자산에서 시점→비중→정수화→체결가격/잔량→비용→FX/기업행동 순 재평가 차분, 합계 잔차 0 요구.
- A3 CRITICAL T07,19. engine.plan:157–184는 매수 대상 포함만 확인하고 매도 방향·수량을 목표 차이와 대조하지 않는다. 목표 보유 중 같은 종목 추가 매수 계획으로 재현. intent에 입력 해시가 없다. execution.modify:132–166은 최신 행이라도 7일 초과를 _claim:218처럼 차단하지 않는다. 이전 정정 이력별 총액도 현재 가격으로 덮일 수 있다. D+8 및 연속 정정 fixture 필요.

## 위험 우선 감사

|ID·위험|코드와 재현|판정 및 영향|
|---|---|---|
|A4 CRITICAL T18|broker/execution.py create:104–116, modify:166, _transmit:168–174. claim commit 직후 halt를 삽입|VERIFIED 가짜 submit 1회. 송신 시각에 상태·세대·유효기간 재확인 없음. 실제 중지 후 송신 방지를 주장할 수 없다|
|A5 CRITICAL T13–14|broker/ledger.py observe:202–225. 동일 REST 주문 2→5→2|VERIFIED 마지막 DUPLICATE. 과거 digest가 현재 회귀 판정보다 앞선다. 기존 수량은 유지되나 조사 차단 누락. _balances:346–392는 as_of에도 최신 주문 전체와 현재 부모를 사용. 늦은 부모 체결·과거 조회 T14 추가|
|A6 CRITICAL T09,17|safety.utc:25/fresh:32에 None과 1초 뒤 now. toss.prices:126은 길이와 집합 포함만 검사|VERIFIED 누락 시각이 현재로 치환되어 통과 가능. 전 경로 통과는 미검증. A,B 대신 A,A 및 float 입력도 별도 거부 필요|
|A7 CRITICAL T21|execution.recover:243–261, _ack:183. 다른 소유자의 op와 동일 경제조건 증빙 조합|정적 확인. operation 조회에 계좌 조건 없음. reference 존재와 요청 해시 비교만으로 외부 진위·정정 부모 증명 불가. proof 전체 저장 위험|
|A8 CRITICAL T22,25|stream._claim:43, _state:54, session:124–151, execution.reconcile:263–288|90초 후 B 선점 중 A scan 재개. 상태 UPDATE만 fenced, ingest·scan은 소유 세대 미전달. cash 승인 후 power 실패 시 이전 broker 스냅샷과 섞일 가능성. queue empty 직후 이벤트와 READY 경쟁. 정적 위험, 실제 경합 BLOCKED|
|A9 HIGH T08,12|execution_cli.main:112–132 매 호출 새 client, toss._auth:95 인스턴스 잠금. stream.session:106–151 동기 REST 중 ping 지연|다른 프로세스 토큰 갱신으로 기존 토큰 폐기 가능. 긴 scan과 PONG 경쟁을 재생. 기존 WS 종료 여부 미확인|
|A10 CRITICAL T15–16,24|execution_cli.main:95–104,117 및 backup:50–61. FX 배치 둘째 행 실패 또는 복사 직후 종료|행별 커밋으로 일부 반영 가능. backup 완료 후 중지 플래그 수정 전 종료하거나 구본 복원 시 외부 세대 증명 없음|
|A11 HIGH T01,26|tests/conftest.py:6, scripts/check_safety_mutations.py:main, tests/test_execution_ledger.py:evidence|connect 패치는 자식·네이티브 전체 격리 증거가 아니다. 변이 exit 1은 실패 원인을 보장하지 않는다. 일부 기대 잔고가 동일 ledger.balances에서 파생됨|

프로브 코드는 baseline-results.json에 있다. A4–6은 결함을 관찰하는 단언이므로 수정 후 반대 안전 단언으로 교체한다. 그 밖의 정적 시나리오는 행별 T 입력으로 검증 전까지 UNVERIFIED다.
