---
title: Terminal-Bench 4.0으로 평가한 a13n Harness
description: a13n은 Terminal-Bench 4.0 과제 62개 중 36개를 통과했습니다. 추론 비용은 61개 과제에 Codex의 과제별 캐시 적중률을 적용해 추정했습니다.
date: '2026-11-03'
authors: [a13n team]
report:
  title: 'a13n Harness × Terminal-Bench 4.0: Comparable pass rate and inference cost'
  url: https://github.com/converge-ai-labs/agent-foundation/discussions/1015
  author:
    name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

[a13n Harness](/docs/a13n-harness/)에서 GPT-6.1 Sol의 추론 수준을 최대로 설정하고 Terminal-Bench 4.0 과제 62개를 실행했습니다. a13n은 \*\*36개 과제(58.06%)\*\*를 통과했습니다. Codex 0.159.0의 공개 결과에서 같은 과제만 골라 통과율을 다시 계산하면 \*\*58.77%\*\*입니다. 관측된 차이는 약 **0.7%포인트**였습니다.

공식 토큰 사용량 기록이 모두 있는 과제 61개에서 추론 비용 추정치는 **a13n이 $98.73**, **Codex가 라운드당 $97.70**이었습니다. **a13n의 비용은 Codex의 과제별 캐시 적중률을 적용한 추정치입니다.** a13n의 실제 캐시 성능이나 청구액을 측정한 값은 아닙니다. [평가 보고서](https://github.com/converge-ai-labs/agent-foundation/discussions/1015)

![a13n과 Codex의 통과율 및 추론 비용](results.svg "그림 1. 통과율은 양쪽에 공통으로 포함된 과제 62개를 기준으로 계산했습니다. 비용은 공식 사용량 기록이 모두 있는 과제 61개를 기준으로 계산했습니다. a13n의 비용은 공식 과제별 캐시 적중률로 추정했으며, 양쪽 비용 모두 다른 시도와 머신 비용을 제외했습니다.")

비용에는 채택한 실행이나 최종 실행만 반영했습니다. 다른 시도와 머신 비용은 제외했습니다.

## 같은 과제 62개로 비교

| 조건               | a13n Harness                                       | 공식 Codex                      |
| ------------------ | -------------------------------------------------- | ------------------------------- |
| 모델 및 추론 수준  | GPT-6.1 Sol, `max`                                 | GPT-6.1 Sol, `max`              |
| 과제 집합          | Terminal-Bench 4.0.0 과제 66개 중 62개             | 동일한 과제 62개                |
| 채점 결과          | 36개 통과, 26개 실패                               | 채점된 기록 308건 중 181건 성공 |
| 집계에 포함한 실행 | 과제당 최종 결과 1건                               | 과제당 최종 기록 5건            |
| 빌드               | `4eb06e8` 기반에 로컬 변경 사항을 반영한 개발 빌드 | Codex 0.159.0                   |

공식 최종 기록 310건 중 308건에 유효한 점수가 있었습니다. 점수가 없는 2건은 Codex 통과율의 분모에서 제외하되, 비교 대상 과제는 62개로 유지했습니다. 집계에 포함한 실행 횟수가 서로 다르므로, 이 관측 결과만으로 통계적 동등성을 판단할 수는 없습니다.

## 비용 추정치가 보여 주는 것

`cumulative-layout-shift`의 공식 실행 5건 중 1건에 사용량 기록이 없습니다. 비용 비교에서는 이 과제를 양쪽에서 모두 제외했습니다. 나머지 61개 과제에서 a13n의 추정 비용은 라운드당 **$1.03**, 약 **1.1%** 더 높았습니다.

a13n의 입력·출력 토큰 수는 그대로 두고, 각 과제에 해당하는 공식 캐시 적중률을 적용해 비용을 합산했습니다. 이렇게 하면 캐시 조건을 고정한 채 같은 적중률을 적용했을 때의 토큰 사용 비용을 비교할 수 있습니다. 두 추정치가 비슷하다는 결론은 이 가정에서만 성립하며, 실제 캐시 성능이나 추론 지출이 같다는 뜻은 아닙니다. [비용 산정 방식](https://github.com/converge-ai-labs/agent-foundation/discussions/1015)

과제 62개 전체로 범위를 넓히면 a13n의 추정 비용은 $106.88이고, 공식 기록에서 확인할 수 있는 비용은 라운드당 $102.53입니다. 이 범위에는 공식 사용량이 누락된 기록이 있어 두 합계의 집계 범위가 다릅니다.

## 호스트 리소스 제약으로 제외한 과제 4개

Terminal-Bench 4.0에는 과제 66개가 있습니다. 평가 호스트에는 CPU 스레드 12개와 약 32 GiB의 메모리가 있었고, 제외된 과제의 요구 사항을 충족하는 NVIDIA GPU는 없었습니다. 아래 과제 4개는 양쪽에서 모두 제외했습니다.

| 제외한 과제             | 리소스 제약                                    |
| ----------------------- | ---------------------------------------------- |
| `fp8-rmsnorm-gemm`      | 필요한 GPU 기능을 사용할 수 없음               |
| `jax-speedrun-gpu`      | 필요한 GPU 기능을 사용할 수 없음               |
| `math-eval-grader`      | 필요한 GPU 기능을 사용할 수 없음               |
| `live-database-cutover` | CPU 16개 필요. 호스트에는 스레드 12개가 있었음 |

## 과제 실행 방식

Harbor 0.23.0으로 과제별 Docker 컨테이너를 준비했습니다. 실제 Harness UI 앱에서 내장 파일·셸 도구를 모델에 제공하고, 필요에 따라 과제에 명시된 스킬과 MCP 서비스를 연결했습니다. 통과 여부는 각 과제의 검증기가 결정했습니다. 평가에 사용한 a13n 빌드에는 기준 커밋 `4eb06e8` 이후의 로컬 변경 사항이 포함되어 있습니다. **공개 보고서에는 이 변경 사항의 패치나 전체 빌드 매니페스트가 없습니다.** 정확히 재실행하려면 기준 커밋 외에도 이 빌드 정보와 실행 설정이 필요합니다.

데이터셋은 Terminal-Bench 4.0.0입니다. 버전에 따라 리소스, 환경, 지침, 검증기가 달라지므로 벤치마크 버전도 비교 조건에 포함됩니다. [Terminal-Bench 4.0 릴리스 노트](https://www.tbench.ai/news/terminal-bench-4-0)

## a13n 실행하기

[Harness UI](https://a13n.dev/docs/a13n-harness-ui/)에서 에이전트와 상호작용하며 과제를 수행할 수 있습니다. [Harness 문서](https://a13n.dev/docs/a13n-harness/)에서는 Python 애플리케이션에 에이전트를 내장하는 방법을 안내합니다.

[전체 평가 보고서](https://github.com/converge-ai-labs/agent-foundation/discussions/1015)에서 평가 결과, 제외 내역, 비용 산정 내역을 확인할 수 있습니다. 다른 모델과 과제 집합으로 진행한 평가 결과는 [Kimi K3와 FrontierHarness Eval로 평가한 a13n Harness](/blog/ko/frontierharness-eval-kimi-k3/)에서 확인할 수 있습니다.

[코딩 에이전트 워크벤치(영어)](/use-cases/coding-agent-workbench/)에서 대화형 작업 흐름을 볼 수 있습니다. [하네스 엔지니어링이란](/blog/ko/what-is-harness-engineering/)은 하네스가 모델 루프를 실행하고 도구 호출을 검토하며 중단된 작업을 재개하는 방식을 설명합니다.
