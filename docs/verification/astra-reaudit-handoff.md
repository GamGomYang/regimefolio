# Astra 독립 재감사 인계

**READY_FOR_FINAL_INDEPENDENT_REAUDIT**. 실제 출발 HEAD는 5159d6d이다. 요청에 적힌 355386e 이후 FRED 증빙 커밋과 기존 월말 작업본을 포함했다. 커밋·푸시를 수행하지 않았다. 현재 인덱스와 작업 트리의 내용이 다른 파일이 있으므로 재현에는 최종 파일 내용이 필요하다.

## 재현 결과

기준선 280개에서 최종 426개로 증가했다. 기준선 노드 모두 포함, 실패·오류·skip 0. 공표 근거 누락을 주입한 두 경고가 있었다. 기존 변이 10/10·15/15·13/13과 신규 9/9를 검출했다. compileall과 diff 공백 검사를 통과했다. 전체 JUnit과 수집 노드 및 실행 소스 식별자를 대조한 매트릭스는 final-offline-test-matrix.json이다.

독립 복사본에서 다음을 실행한다. macOS 네이티브 격리 시험에는 OS가 자식 프로파일 설치를 허용해야 한다. HTTP/WS 통합 시험은 루프백 리스닝이 필요하다. 운영 DB 파일은 복사할 필요가 없다.

```sh
mkdir -p results
.venv/bin/python -m pytest -q tests --junitxml=results/reaudit.xml
.venv/bin/python scripts/build_verification_matrix.py --junit results/reaudit.xml --output results/reaudit-matrix.json
.venv/bin/python scripts/check_safety_mutations.py
.venv/bin/python scripts/check_verification_mutations.py
.venv/bin/python scripts/check_phase_next_mutations.py
.venv/bin/python scripts/check_forward_mutations.py
.venv/bin/python scripts/benchmark_forward.py
.venv/bin/python -m compileall -q broker scripts tests *.py
git diff HEAD --check
```

## 우선 반증할 사항

1. 동일 값·동일 판본의 반복과 A→B→A를 구별하고, 원본 기록 후 프로세스 종료 시 사용 가능한 시각이 과거로 이동하지 않는지 확인한다. 입력 해시·영수증·회원 판본을 독립 파서로 대조한다.
2. 조기 폐장·DST·월말 휴장일, 다음 개장 정각, 지속 시간이 긴 계산 도중 마감 경과, 저장 지연을 재생한다. 전향 원장이 기존 실거래/엄격 포트폴리오의 테이블에 쓰지 않는지 확인한다.
3. 주문 목록에서 아는 주문이 빠지는 경우와 목록이 서로 바뀌는 경우를 분리한다. 응답 유실 직후와 599/600/601초에서 재호출하고 외부 가짜 수신기 집계를 대조한다.
4. 정정 체인의 부모 지연 체결·수수료, 결제·환전의 과거 시점별 전표를 비교한다. 저장 이력이 없는 기존 계좌에서 과거 완전성을 주장할 수 없어야 한다.
5. 자식 네트워크 격리, 보호 경로, 합성 비밀, 백업 게시 직전 실패, SQLite 저널 쓰기 실패의 원인을 함께 확인한다. 실제 배포 호스트의 파일 권한·원격 불변 저널은 별도 검증 대상이다.

## 매트릭스와 게이트

T10·T11·T14·T26이 기존 독립 매트릭스의 NOT_IMPLEMENTED에서 부분 시험이 연결된 BLOCKED로 이동했다. 다른 25행의 상태 변화는 0건이다. T27–29는 실제 계좌·승인 대상이고 이번 합성 시험으로 수행하지 않았다.

|게이트|판정|남은 근거|
|---|---|---|
|G0|NO-GO|독립 실행자가 최종 파일·JUnit·변이 실패 원인을 재검증해야 한다.|
|G1|NO-GO|실거래일 가격 판본의 원천 공표·마감 전 수신과 다음 세션까지의 관측이 필요하다.|
|G2|NO-GO|공식 주문 계약 및 관측 공통 시점의 외부 증빙이 필요하다.|
|G3|NO-GO|실제 체결 귀속과 결제·미결제 원천 잔액의 독립 대사가 필요하다.|
|G4|NO-GO|실제 정정·취소 및 의도 귀속에 대한 외부 증빙이 필요하다.|
|G5|NO-GO|동시 롤백에 견디는 독립 원격 저널과 복원 절차 검증이 필요하다.|
|G6|NO-GO|운영 권한·인증·배포 환경의 격리와 비밀 관리 근거가 필요하다.|
|G7–G9|모두 NO-GO|선행 인증 및 별도 승인·외부 관측이 필요하다.|

실거래일 관측은 EXTERNAL_OBSERVATION_PENDING이다. Yahoo 직접 표본은 429였고, 공개 Git 파일과 Sharadar 날짜만으로 해당 판본의 분 단위 공표시각을 확인할 수 없다. 현재 공개 응답들에서 수집한 SHA-256과 시각은 final-offline-evidence.json을 참조한다.
