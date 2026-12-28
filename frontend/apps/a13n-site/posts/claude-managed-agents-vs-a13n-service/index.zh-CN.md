---
title: Claude Managed Agents 与 a13n Service：部署边界对比
description: 对照 Claude Managed Agents 的三种部署方式与自托管 a13n Service，比较控制面、沙箱归属、推理路由、许可与运维责任。
date: '2026-12-28'
authors: [a13n team]
---

沙箱由谁运行、会话历史存在哪里、模型请求发向哪里，是三个独立的部署决策。自托管沙箱把命令和文件操作放到自己的基础设施上；自托管控制面还会把 Agent 循环与持久化会话历史一并迁入。模型请求的去向仍由推理端点决定。

## 对比四种部署方式

本文以 2026 年 12 月 28 日的文档为准。表中 Claude 托管服务两行以 Claude API 部署为例，使用[测试版请求头（英文）](https://platform.claude.com/docs/en/managed-agents/overview) `managed-agents-2026-04-01`。在 Amazon Bedrock 上，托管服务由 AWS 运营。

| 部署方式                          | 控制面与会话历史                                                              | 命令和文件操作                                                                                | 模型路由                                                                                                                           | 许可与获取方式                                                                                                                                                                 | 使用方的运维责任                                          |
| --------------------------------- | ----------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------- |
| Claude Managed Agents：云端沙箱   | Anthropic 托管服务并保存会话历史。                                            | 默认由 Anthropic 为每个会话创建一个新的 Linux 容器。                                          | 通过托管服务调用 Claude。                                                                                                          | 专有托管服务，处于测试阶段。                                                                                                                                                   | 配置 Agent 和访问权限；由 Anthropic 运维服务和沙箱。      |
| Claude Managed Agents：自托管沙箱 | Anthropic 托管服务；会话历史和工具结果会发给该服务。                          | 由自己的 Worker 在自有沙箱中运行命令和文件工具。                                              | 通过托管服务调用 Claude。                                                                                                          | 专有托管服务的测试版；需配置自托管环境和 Worker。                                                                                                                              | 运维 Worker 和沙箱容量，管理网络和文件系统边界。          |
| Claude Managed Agents：完整自托管 | 自行运行 `cma-server` 和 Console，使用 PostgreSQL 16+ 持久化历史。            | 自有 Worker 运行沙箱。                                                                        | 默认使用 Claude API；也可接入 Amazon Bedrock、由 Google 管理的 Claude Models on Google Cloud、Microsoft Foundry 或自定义模型网关。 | 联系 Anthropic 客户团队获取服务端下载权限，适用其专有软件许可协议。                                                                                                            | 运维服务端、数据库、身份集成和 Worker，管理推理连接。     |
| a13n Service                      | 自行运维控制面和 Console；共享部署使用 PostgreSQL、Redis 和 S3 兼容对象存储。 | 可接入运行 Envd 的本地机器，也可创建 Docker、Kubernetes、Cloudflare Containers 或其他云沙箱。 | 可选 OpenAI、Anthropic、Gemini 等提供方，也可接入自托管的 vLLM 或 Ollama 等端点。                                                  | Apache-2.0；[源代码](https://github.com/converge-ai-labs/agent-foundation)和[容器镜像](https://github.com/converge-ai-labs/agent-foundation/pkgs/container/a13n-service)公开。 | 运维控制面、Worker 和存储，管理访问策略及所选环境提供方。 |

Anthropic 的[环境选择指南（英文）](https://platform.claude.com/docs/en/managed-agents/choosing-an-environment)介绍了默认云端沙箱以及托管控制面搭配自托管沙箱的方式。[自托管服务端指南（英文）](https://platform.claude.com/docs/en/managed-agents/self-hosted)说明了完整自托管的构成和获取方式，[推理提供方指南（英文）](https://platform.claude.com/docs/en/managed-agents/self-hosted/inference-provider)列出了路由选项。两种产品各自定义 API 和会话模型。

## 按数据流划定边界

如果构建需要私有文件或内部依赖，沿数据流检查三个位置：沙箱能读到什么、哪些工具结果会离开沙箱、模型请求包含什么。Claude Managed Agents 使用托管控制面和自托管沙箱时，命令和文件操作在自己的 Worker 上执行，而工具结果与会话历史会发给托管服务。部署 `cma-server` 后，会话历史保存在自己的基础设施中。每次调用模型时，服务端都会把截至该调用的会话内容发送给配置的推理提供方，其中包括此前的工具输入与结果。

a13n Service 的存储、执行环境提供方和模型端点可以分别选择。[Service 文档](/docs/zh-CN/a13n-service/)说明了这些部署职责，[执行环境指南](/docs/zh-CN/a13n-service/environments/)介绍了 Service 可以创建或接入的执行目标，[自托管 Agent 服务用例（英文）](/use-cases/self-hosted-managed-agents/)则追踪了应用请求从受理、执行到读取持久化结果的过程。

## 演练自己的运维工作

先按 [a13n Service Docker Compose 快速入门](/docs/zh-CN/a13n-service/get-started/)启动环境。准备共享部署时，需要安排存储备份与恢复、Worker 替换、身份接入与凭据轮换，并为沙箱预留容量。[自托管 AI Agent 平台实践](/blog/zh-CN/self-hosted-ai-agent-platform/)跟踪了 Worker 故障后的检查点恢复，也说明了为何外部写入需要单独核对结果。
