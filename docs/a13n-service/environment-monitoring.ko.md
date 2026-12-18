---
title: 환경 모니터링
description: Console에서 샌드박스의 CPU, 메모리, 디스크, 네트워크 사용량을 차트로 확인하고, Prometheus나 VictoriaMetrics를 연결해 환경 텔레메트리 이력을 조회합니다.
---

환경 모니터링을 사용하면 에이전트 실행과 별개로 Envd 대상의 CPU, 메모리, 네트워크, 디스크 활동을 확인할 수 있습니다. **Local Cache**를 선택하면 메트릭 데이터베이스 없이 바로 차트를 볼 수 있습니다. 이력을 지속적으로 보관하려면 외부 백엔드를 추가합니다. Service 자체의 상태와 실행 사용량은 [Service 모니터링](monitoring.md)을 참고하세요.

## 환경에 데이터 소스 연결 및 확인

관리 권한이 있는 환경, 지원되는 Envd 대상, 모니터링을 활성화한 Service 배포가 필요합니다. Local Cache는 외부 HTTP 대상과 Docker/E2B의 관리형 `envd_http` 대상을 지원합니다. 대상이 실행 중이고 Envd 샘플러가 활성화되어 있어야 합니다.

1. Console에서 환경을 엽니다. **Monitoring**에서 **Configure**를 선택합니다.
2. **Metrics data source**를 **Local Cache**로 설정하고 **Save selection**을 선택합니다. Docker/E2B에서 관리형 `envd_http` 환경을 새로 만들 때는 생성 전에 소스를 선택해야 Service가 10초 간격으로 동작하는 샘플러를 활성화합니다.
3. 기존 대상에서 샘플링이 꺼져 있다면 운영자에게 [Envd 샘플러](../a13n-envd/configuration.md#system-information-and-resource-monitoring)를 활성화해 달라고 요청합니다. 소스를 선택하거나 기존 환경을 시작해도 데몬의 설정은 바뀌지 않습니다.
4. 대상에서 샘플이 수집되면 **Open dashboard**를 선택합니다. 최근 시간 범위를 선택하고 **Query details**에서 데이터가 얼마나 최신인지, 실제로 어느 범위까지 들어왔는지 확인합니다. 평소 작업을 실행해 리소스 사용량이 어떻게 달라지는지 살펴봅니다.

Local Cache는 담당 Service 프로세스의 메모리에 샘플을 보관합니다. Redis는 복제본 간 소유권과 쿼리를 조율합니다. 프로세스가 재시작되거나 소유권이 바뀌면 이력이 사라질 수 있으므로, 이런 상황에도 이력을 보존하려면 외부 백엔드를 사용합니다.

HTTP로 최근 15분 데이터를 확인할 수도 있습니다. `A13N_SERVICE_URL`에는 Service 오리진을, `A13N_API_KEY`에는 읽기 권한이 있는 워크스페이스 키를, `ENVIRONMENT_ID`에는 선택한 환경의 ID를 지정합니다. 비공개 환경에 접근하려면 소유자 또는 관리자 권한도 필요합니다. 다음 셸 예제에서는 `curl`과 `date`의 Unix 타임스탬프(초 단위)를 사용합니다.

```sh
END=$(date +%s)
START=$((END - 900))
curl --fail-with-body --silent --show-error \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H 'Content-Type: application/json' \
  --data "{\"metric\":\"system_memory_used_bytes\",\"history\":\"temporary\",\"start\":$START,\"end\":$END,\"step\":60}" \
  "${A13N_SERVICE_URL%/}/api/v1/environments/$ENVIRONMENT_ID/metrics/query"
```

Local Cache에서는 `observation.status`와 `history.series`를 확인합니다. 연결을 저장한 뒤 새 샘플과 차트의 데이터 포인트가 들어오는지 확인하면 텔레메트리가 수집되고 있는지 알 수 있습니다. 차트가 계속 비어 있으면 선택한 소스, 대상의 준비 상태, 샘플러부터 확인합니다. 풀 방식 소스라면 `GET /api/v1/environments/{environment_id}/metrics/collector`와 수집기에 표시되는 대상 상태도 확인합니다.

API 클라이언트는 환경을 만들 때 `metrics_data_source_id`를 지정하거나, `If-Match`에 환경의 ETag를 넣어 `PUT /api/v1/environments/{environment_id}/metrics-binding`을 호출합니다. 연결을 해제하려면 소스 ID를 `null`로 지정합니다. 외부 대상에 사용자 지정 소스를 선택하거나 사용자 지정 식별 라벨을 쓰려면 관리자의 승인이 필요합니다.

관리형 환경을 만들면 `metrics_application`에 시작 시 사용한 소스 버전과 수집 방식이 기록됩니다. `applied_at`으로 해당 설정을 적용해 생성했음을 확인할 수 있습니다. 실제 데이터가 들어오는지는 수신기에서 확인합니다. 이미 샘플링 중인 대상이라면 나중에 프록시 또는 풀 방식을 선택해 현재 수집 방식을 변경할 수 있습니다. 네이티브 내보내기 설정을 바꾸려면 대상을 재구성하거나 교체해야 합니다. 소스 연결을 해제하거나 소스를 비활성화해도, 이전에 주입된 인증 정보는 해당 내보내기 구성 요소를 폐기하거나 재구성하기 전까지 대상에 남습니다.

## Console에서 대시보드 사용

**Environments → Metrics**를 열고 환경 또는 모니터링용 Device를 선택합니다. 대상 선택 목록에서 이름, ID, `region=west` 같은 라벨로 검색할 수 있고, 유형, 상태, 데이터 소스 필터를 함께 적용할 수 있습니다.

시간 범위 버튼으로 최근 기간, 절대 날짜 범위 또는 자동 새로고침을 선택합니다. 차트에서 구간을 드래그해 확대하고, **Back to live**를 선택해 실시간 새로고침을 재개합니다. 차트 위에 마우스를 올리면 같은 시점의 값을 비교할 수 있고, 범례를 클릭하면 해당 시계열을 숨길 수 있습니다. 시계열이 네 개를 넘는 패널에서는 시계열 검색을 사용할 수 있습니다.

기본 제공 **Environment overview**나 사용자 지정 대시보드를 원하는 대로 구성하려면 다음과 같이 합니다.

1. **Edit dashboard**를 선택해 패널을 추가하거나 편집합니다.
2. 유형이 정의된 환경 또는 Device 메트릭을 선택합니다. 관리자는 데이터 소스를 선택하고 PromQL을 직접 입력할 수도 있습니다. Local Cache는 유형이 정의된 메트릭만 지원합니다.
3. **Run queries**를 선택해 결과를 확인한 뒤 **Apply panel**을 선택합니다. 단위, 표시 방식(시계열 또는 통계), 패널 크기를 설정합니다.
4. 패널을 원하는 위치로 끌어 놓고 **Save dashboard**를 선택해 레이아웃을 공유합니다. **Discard**는 초안을 버립니다. **Restore defaults**는 기본 레이아웃을 초안에 적용하므로 별도로 저장해야 합니다.

대시보드를 편집하려면 워크스페이스 쓰기 권한이 필요합니다. Console 안에서 다른 화면으로 이동해도 대시보드별 초안은 유지됩니다. 페이지를 새로고침하거나 로그아웃하기 전에는 저장합니다. 다른 사용자가 먼저 저장해도 직접 다시 불러오기 전까지 초안은 남아 있습니다.

차트는 약 600개의 평가 시점을 요청하고 패널당 최대 32개 시계열을 표시합니다. **Query details**에서 결과가 잘렸는지, 보존 기간과 실제 데이터 범위는 어느 정도인지 확인한 뒤 규모가 큰 쿼리는 범위를 좁힙니다. 새로고침에 실패하면 오류와 함께 이전 결과가 별도 표시되어 남을 수 있습니다. 관측값이 없는 구간은 선이 끊겨 표시됩니다. 대시보드 레이아웃은 계속 보존되지만 Local Cache 샘플은 임시로 보관됩니다.

## 데이터 소스 선택

<span id="confirm-a-deployment-preset"></span> <span id="bootstrap-an-optional-collector"></span> <span id="vmagent"></span> <span id="grafana-alloy"></span> <span id="reconciliation-and-retirement"></span> <span id="connect-a-reverse-device"></span> <span id="query-and-size-temporary-history"></span>

- [환경 수집기 운영](environment-collectors.md)
