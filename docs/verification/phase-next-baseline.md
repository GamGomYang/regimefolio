# Phase A 재현과 검토 범위

2026-12-17 KST. 마지막 요청을 계획 검토와 다음 작업 판단으로 해석했다. Phase A를 실행하고 B·C의 우선순위를 정할 합성 반례를 추가했다. 이전 보고서, 운영 코드와 기존 테스트는 보존했다.

## 작업 경계와 결과

git rev-parse HEAD, git status --short, git diff, git diff --cached와 git ls-files -s를 확인했다. 외부 프로젝트의 regimefolio/는 별도 gitlink 165dc7ea3fe72e3c08fa1cf2f930de06b0b931f8이다. 내부 저장소를 실행하거나 수정하지 않았다. Python 3.14.6과 requirements.txt의 10개 고정 버전이 일치했다. 운영 DB, 실제 자격 증명, 외부 명세 조회를 사용하지 않았다.

첫 복사본은 .gitignore와 Git 저장소 정보가 없어 test_gitignore_protects_runtime_files가 실패했다. 229 통과와 1 실패를 보존했다. 동일 HEAD의 무시 규칙과 임시 Git 초기화 후 230 수집, 230 통과, 실패·오류·건너뜀 0, 30.68초. 수집 집합과 JUnit 통과 집합이 일치했다. 긴 매개변수 한 건은 해시로 기록했다. compileall 통과. 합성 로컬 HTTP·WS 포함.

```sh
repo=$(git rev-parse --show-toplevel)
tmp=$(mktemp -d)
mkdir "$tmp/src"
git archive 359afb63e31f63271577a47383397e37fdcd9804 -- '*.py' requirements.txt docs .gitignore .githooks | tar -xf - -C "$tmp/src"
ln -s "$repo/.venv" "$tmp/src/.venv"
cd "$tmp/src"
git init -q
.venv/bin/python -m pytest --collect-only -q tests > ../nodes
.venv/bin/python -m pytest -q tests --tb=no --junitxml=../baseline.xml
.venv/bin/python scripts/check_safety_mutations.py
.venv/bin/python scripts/check_verification_mutations.py
.venv/bin/python scripts/build_verification_matrix.py --junit ../baseline.xml
.venv/bin/python -m compileall -q broker scripts tests live_core.py backtest.py fetch_data.py
```

변이 실행 시 두 스크립트를 runpy로 호출하고 원래 판정 함수를 그대로 호출하는 관찰기로 임시 JUnit이 삭제되기 전에 노드와 실패 조건을 수집했다. 직접 재현 명령은 위와 같다. 10/10 및 15/15. 후속 15개는 앞선 8개를 포함한다. 소스는 mutation-results의 observer_source에 있다.

## 기록 차이

- 205건은 implementation-results와 독립 재감사 시점이다. offline-followup의 230건이 이번 HEAD에서 재현됐다.
- api-contract-audit와 이전 구현 자료의 AsyncAPI 미확보 기록 뒤에 independent-reaudit-results의 2026-12-16 15:14 UTC REST 1.2.32 및 AsyncAPI 1.2.3 해시 기록이 있다. 생성기 T08·12 문구는 이 차이를 반영하지 않는다. 이번에 원본을 재확인하지 않았다.
- 생성기 결과 BLOCKED 19, NOT_IMPLEMENTED 10은 이전과 동일하다. 생성기는 연결된 행을 무조건 BLOCKED로 둔다. 전체 230건 중 연결된 노드 39건만 남긴 JUnit도 종료 코드 0이었다. 전체 통과의 독립 증명으로 쓸 수 없다. 재현은 testcase의 classname을 경로로 변환해 test_nodes 합집합 이외 항목을 제거하고 tests를 39로 바꿔 같은 명령으로 실행한다. 변경 보고서는 임시 복사본에서만 사용했다.

## 반례 재실행

아래에서 reports는 새 문서가 있는 원본 경로다. 임시 복사본 안에서 실행한다. 관찰 출력은 evidence의 observed와 비교한다. 실행 종료 코드만으로 반례가 해소됐다고 판단하지 않는다.

```sh
reports="$repo/docs/verification"
.venv/bin/python - "$reports/phase-next-evidence.json" <<'PY'
import json, pathlib, subprocess, sys
for key, item in json.load(open(sys.argv[1]))['probes'].items():
    path = pathlib.Path(key+'.py')
    path.write_text(item['source'])
    observed = json.loads(subprocess.check_output([sys.executable,str(path)]))
    print(key, observed == item['observed'], observed)
PY
```

## 공통 증거

시작 main 359afb63e31f63271577a47383397e37fdcd9804, 작업 트리와 인덱스 깨끗함. 변경은 phase-next 문서 4개와 JSON 2개뿐이다. 기준선 재현 명령은 [baseline](phase-next-baseline.md), 전체 노드와 T01–T29 전후 판정 및 반례 원문은 [evidence](phase-next-evidence.json), 변이별 위치와 실패 조건은 [mutation-results](phase-next-mutation-results.json), G0–G9 근거와 Astra 작업은 [handoff](phase-next-handoff.md)에 있다. 추가 반례는 수정 전 관찰이다. 수정 후 GREEN과 신규 변이 검출은 미실행이다.
