# 사용 가이드

## 데이터 갱신과 운용

저장소 루트에서 가상환경을 활성화한 뒤 실행합니다.

```bash
source .venv/bin/activate
python daily_job.py
```

`실전 테스트`에서 시작일·초기자금·Shadow 비용을 저장합니다. 시작일 이후의 월말 확정 신호와 다음 거래일 가격이 있어야 Shadow 결과가 생성됩니다.
월말 신호를 확인한 뒤 외부에서 직접 매매하고, 거래일·신호일·수량·체결가·수수료를 입력합니다.

`--skip-fetch`는 기존 DB로 계산하는 옵션입니다. 데이터를 수집하지 않지만 신호·NAV·실행 기록은 저장합니다.
백테스트 화면까지 새 데이터로 갱신하려면 `python backtest.py`를 실행하고 앱을 재시작합니다.

## 전향 관측

`daily_job.py`는 기존 시장 DB에서 원천 공표와 수신 시각을 확인합니다. 초기 가격에 공표 증빙이 없으면 신호가 보류될 수 있습니다. 전향 모의 운용은 `observe_market.py`로 별도 아카이브에 실제 수신 기록을 남깁니다. 기존 대시보드와 별도로 CLI에서 결과를 확인합니다.

저장소 루트에서 가상환경을 활성화하고 매 거래일 같은 DB를 사용하세요. 미국 거래일 기준 폐장 직후부터 가격을 수집하고 폐장 15분 이후 월말 신호를 확인합니다. 보유 중에는 매 거래일 폐장 후 1시간 안에 평가를 저장해야 합니다. 조기 폐장과 서머타임은 XNYS 달력을 따릅니다.

```bash
mkdir -p results
DB=results/forward-20261226-yahoo.db
python observe_market.py collect --db "$DB" --source yahoo
python observe_market.py collect --db "$DB" --source fred
python observe_market.py verify --db "$DB"
python observe_market.py report --db "$DB" --day 2026-12-31
python observe_market.py forward --db "$DB"
python observe_market.py replay --db "$DB"
```

새 관측을 시작할 때는 DB 경로를 새 파일로 지정합니다. 각 수집 결과에서 실패 종목을 확인하고 마감 전에 `--symbol XLE`처럼 해당 종목만 다시 요청합니다. FRED CSV 실패 시 공식 표를 자동으로 시도하며 `--version table`로 직접 지정할 수 있습니다. `report`에서 거래일과 요청 시작, 수신·저장 시각을 확인하세요. 이전 날짜 자료를 다시 받아도 과거 시점으로 소급하지 않습니다.

현재 프로젝트 달력 기준 한국 시각 2027년 1월 1일 06:00에 미국 12월 31일 장이 닫힙니다. 06:15 이후 신호를 확정하고 다음 개장인 1월 4일 23:30 전에 `FORWARD_SIGNAL`을 확인하세요. 1월 5일 06:00~07:00에 1월 4일 가격을 수집하고 `FORWARD_VALUATION`과 재생 `VERIFIED`를 확인합니다. `PENDING`은 평가 기록이 없거나 집행 예정 신호가 남은 상태입니다.

### 체크포인트 별도 보관

독립 관리자가 관리하는 별도 저장소에 매번 새 파일명으로 내보내고 출력된 SHA-256을 별도 권한의 기록에 고정합니다. 아래 경로는 실제 마운트 경로로 바꾸세요. 복원한 DB에도 동일한 검증을 수행합니다.

```bash
CP=/Volumes/Archive/forward-20261231.json
python forward_checkpoint.py export --db "$DB" --checkpoint "$CP"
python forward_checkpoint.py verify --db "$DB" --checkpoint "$CP" --sha256 "$PINNED_SHA256"
```

검증은 기존 행 전부와 스키마를 대조하고 새 행의 추가를 허용합니다. `CHECKPOINT_MATCH`와 재생 결과를 함께 확인하세요. 별도 해시 기록을 확보하기 전에는 로컬 DB와 체크포인트의 동시 변경을 검출할 근거가 부족합니다.

## macOS 자동 실행

```bash
./scripts/macos/install.sh
launchctl print "gui/$(id -u)/com.inflation-compass.daily"
```

설치 스크립트는 현재 프로젝트와 사용자 홈 경로로 LaunchAgent를 생성하고 즉시 작업을 시작합니다.
가상환경과 초기 데이터를 먼저 준비하세요. 설치된 프로젝트 폴더를 이동했다면 다시 설치해야 합니다.
Mac이 꺼져 있거나 잠든 동안에는 작업이 실행되지 않습니다.

수동 실행과 자동 실행 중지:

```bash
./scripts/macos/run_daily.sh
./scripts/macos/uninstall.sh
```

- 실행 로그: `logs/daily_job.log`, `logs/daily_job_error.log`
- 데이터 및 운용 기록: `data/inflation_compass.db`
- 날짜별 백업: `data/backups/`

## 분석 도구와 검증

```bash
# 기존 DB 결과로 문서용 차트 생성
python -m scripts.plot_results

# 신호 시차·비용별 실험
python -m research.t5yie_scenarios

# 과거 시점의 FRED 데이터로 분석 — 네트워크 사용
python -m research.alfred_vintage_backtest

# 임시 DB 기반 통합 테스트
python -m pytest -q
```

실험 산출물은 `results/`, 문서용 차트는 `docs/images/charts/`에 저장됩니다.
기존 테스트는 반복 실행 시 신호 중복 방지, 모의·실제 NAV 계산, 필수 가격 누락 시 실패 처리를 검증합니다.
외부 데이터 수집과 전략 수익성은 이 테스트의 검증 범위에 포함되지 않습니다.

## 폴더 구성

| 위치 | 내용 |
|---|---|
| 루트 Python 파일 | 데이터 수집, 백테스트, 일별 작업, 앱 진입점과 운용 계산 |
| `views/` | 분석·운용·전략 설명 화면 |
| `research/` | 시차와 과거 데이터 빈티지 실험 |
| `scripts/` | 차트 생성 및 macOS 자동 실행 |
| `docs/` | 사용 가이드와 이미지 |
| `tests/` | 통합 테스트 |

DB·로그·백업·실험 결과와 개인 메모는 Git에서 제외합니다.

## 계산 참고

기본 백테스트는 수정종가 수익률을 사용하며, 데이터와 지표 준비 기간에 따라 분석 구간이 정해집니다.
Sharpe는 현재 구현에서 무위험수익률을 차감하지 않습니다.
턴오버는 실제 비중의 일중 변동이 아니라 이전 목표 비중과 새 목표 비중의 차이로 계산합니다.
Shadow의 XLP·IEF는 매월 목표 비중을 다시 설정하므로 국면이 같아도 비중 조정이 발생할 수 있습니다.

## 출처

전략 아이디어는 David Varadi의 [Inflation Compass](https://cssanalytics.wordpress.com/2026/07/27/the-inflation-compass-model/)에 기반합니다.
기존 공개 코드의 최초 원본 저장소·참고 커밋·라이선스는 현재 기록으로 특정되지 않았습니다.
전략 글과 코드의 출처는 별개이며, 이 문서는 전체 코드를 독자 구현으로 주장하거나 새로운 라이선스를 부여하지 않습니다.

## 검증 도구와 계좌 모의 대사

### 거래일별 준비 상태

```bash
python observe_market.py readiness --day 2026-12-31 --db results/forward-20261226-yahoo.db
python scripts/long_forward_replay.py --sessions 251 --scenario rotation
python scripts/long_forward_replay.py --sessions 251 --scenario drift
python scripts/check_broker_contract.py --rest results/toss-rest-20261226.json --ws results/toss-ws-20261226.json
```

readiness는 저장된 자료를 읽어 해당 거래일의 가격 누락, 이력 연속성, FRED 최신일과 60세션 전 값, 다음 개장 및 평가 마감까지 남은 초를 표시합니다. INPUTS_AVAILABLE은 입력 상태입니다. 실제 평가·신호는 valuation과 signal, 독립 검증은 replay에서 확인합니다. 평가 마감이 지나면 mark_seconds_left가 음수입니다. missing은 다음 개장 전까지 확보한 가격 중 누락 종목이고, missing_at_mark_cutoff는 폐장 후 1시간 안에 확보하지 못한 종목입니다. 두 값 모두 현재까지 저장된 자료만 반영합니다. 명세 검사는 로컬 원본 두 파일과 고정한 버전·해시를 대조하고 불일치 시 종료 코드 1을 반환합니다.

### 저장 자료로 리허설하기

```bash
python broker_cli.py rehearse --db /path/to/read.db --evidence /path/to/comparison.json
```

읽기 DB에 이미 있는 관측 시각을 두 개 이상 선택합니다. 입력 파일은 아래 형식의 객체를 시간순으로 나열한 JSON 배열입니다. 각 객체는 동일 계좌의 서로 다른 관측을 나타냅니다. 예시 값은 합성 자료입니다.

```json
{
  "account": "1",
  "observed_at": "2025-04-01T15:00:00Z",
  "statement": {
    "account": "1", "as_of": "2025-04-01T15:00:00Z", "source": "independent-statement",
    "holdings": {}, "settled": {"USD": "1050", "KRW": "0"}, "unsettled": {"USD": "0", "KRW": "0"}
  },
  "ledger": {
    "account": "1", "as_of": "2025-04-01T15:00:00Z", "source": "ledger-export", "complete": true,
    "holdings": {}, "settled": {"USD": "1050", "KRW": "0"}, "unsettled": {"USD": "0", "KRW": "0"}
  },
  "plan": {
    "signal_date": "2025-03-31", "confirmed_at": "2025-03-31T21:00:00Z",
    "weights": {"XLP": "0.5", "IEF": "0.5"}, "nav": "1050",
    "fee_buffer": "0.005", "limits": {"XLP": "100", "IEF": "100"}
  }
}
```

보유 수량은 `{"USD:XLK":"2"}` 형식으로 기입합니다. plan을 생략하면 잔고만 비교합니다. 계획이 있으면 저장된 관측 시각의 시세·구매력·매도 가능 수량으로 정수 수량을 계산합니다. 매도 대상이 있으면 매도 목록만 반환합니다. 매수는 체결·결제 자료를 반영한 새 관측으로 다시 계산합니다. 이 비교는 입력 파일의 진위와 공급자의 공통 기준시각을 인증하지 않습니다.

`broker_cli.py transactions`는 실제 계좌 조회를 수행하므로 승인된 읽기 검증 단계에서만 사용합니다. 페이지를 끝까지 읽은 후 통화별 결제 증감과 자료의 한계를 표시합니다. 거래 증감을 기초 잔액으로 사용할 수 없습니다.

### 주문 소비 기록 보관

`python execution_cli.py journal-anchor --db /path/to/execution.db --account 1`은 등록된 원장의 세대와 누적 전송 이력을 해시로 내보냅니다. 최신 값을 독립 저장소에 보관하고 오프라인 복원 시험에서 `restore_epoch(journal_path, expected_anchor=보관값)`으로 대조합니다. 해시가 맞지 않으면 복원본은 격리 상태를 유지합니다. 해시 생략 시 기존 로컬 대조만 수행합니다. 별도 보관 이후 발생한 전송은 다음 값이 고정되기 전까지 동시 롤백 검사 범위에 포함되지 않습니다.
