---
title: 如何自托管 AI agent 平台
description: 用 Docker Compose 启动 a13n Service，上线前验证客户端断线后任务能否继续、工作进程崩溃后如何恢复，以及工作空间权限和 Docker 沙箱各自隔离什么。
date: '2026-12-18'
authors: [a13n team]
---

如果团队要自己决定谁能运行 Agent、任务记录存在哪里、代码在哪台机器上执行，就值得考虑自托管 AI Agent 平台。使用 Agent Foundation（a13n）的开源运行时 [a13n Service](/docs/zh-CN/a13n-service/) 时，团队负责部署和维护 API、Console、工作进程和存储。工作进程调用你选定的模型，在你指定的环境里执行命令。推理和命令执行都可能发生在内网之外。

以普通文本任务为例，客户端断线后，工作进程会在后台继续执行。如果工作进程崩溃，租约到期后，其他工作进程可以从最后一个已提交的检查点接手仍可重试的任务（Run）。谁能查看这次 Run，取决于工作空间权限；代码能访问哪些资源，取决于沙箱提供方及其配置。

## 先在本地跑通一段对话

在装有 Docker Compose 和 `curl` 的可信开发机上，按 [Service 快速开始](/docs/zh-CN/a13n-service/get-started/)启动服务。Compose 会一并启动 PostgreSQL 和 Redis。启动前先检查配置文件：它挂载了宿主机的 Docker 套接字，Service 因此能够控制这台机器的 Docker Engine。

```sh
mkdir a13n-service
cd a13n-service
curl -fL https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/main/deploy/docker/compose/a13n-service.yaml -o a13n-service.yaml
docker compose -f a13n-service.yaml up -d --wait --pull always
curl -fsS http://127.0.0.1:8080/readyz
```

确认响应里有 `"status":"ready"`，然后打开 `http://127.0.0.1:8080` 进入 Console。首位注册者会成为管理员，初始化期间只允许本机访问。多人共用的部署应先按运维人员初始化流程建好账号，再开放访问。源码里的 Compose 文件默认使用 `latest`，正式部署时应固定版本，便于复现。

在**模型 → 添加模型**中接入供应商。进入 **Agents → 手动创建**，选好模型，在指令里要求 agent 从项目记录中提取两项待办。选择**试用 Agent**，发一段样例，再追问第二项具体怎么做。回到 Console 重新打开这段对话，确认两轮消息都在。模型调用可能产生费用，记在所接入的供应商账号上。

接下来，在工作空间 A 里提交一个耗时较长的[测试任务（英文）](/use-cases/self-hosted-managed-agents/)，记下 Run ID，分别验证以下几项。模拟崩溃时，使用单独部署了多个工作进程的临时测试环境。

| 测试方法                                                                                                                             | 预期结果                                                                                                                                                                                                            |
| ------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 断开进度事件流，再打开同一段对话。                                                                                                   | 在 [Console 的调试视图](/docs/zh-CN/a13n-service/inspect-runs/)中，原 Run ID 下能看到进度或已保存的结果，无需重新提交。                                                                                             |
| 等检查点提交后，在还有重试次数时终止当前工作进程。                                                                                   | 租约到期、其他进程接手后，同一次 Run 多了一次执行尝试（Attempt）。检查点之后的操作可能重复执行。                                                                                                                    |
| 分别用 A、B 两个工作空间中有效的 `runner` 密钥请求 `GET /api/v1/runs/{run_id}`。                                                     | 用 A 的密钥能读到这次 Run，用 B 的密钥会收到 `404`。[组织](/docs/zh-CN/a13n-service/identity/)是租户边界，每枚 API 密钥只属于一个工作空间。                                                                         |
| 新建两个没有共享挂载的 [Docker 环境](/docs/zh-CN/a13n-service/environments/)，在其中一个的 `/workspace` 下写入文件，文件名用随机值。 | 另一个容器看不到这个文件。要验证离线构建，在 [Docker 配置](/docs/zh-CN/environments/providers/#docker-runtime)中设置 `execution: native` 和 `disable_network: true`，再从容器内确认无法连接平时可访问的软件包仓库。 |

## 把请求处理和任务执行分开部署

Compose 默认使用 `all` 角色。跨主机部署时，可以把 `control` 副本放在应用入口之后，`worker` 副本放在私有网络中。两种角色要能访问同一套 PostgreSQL、Redis、兼容 S3 的对象存储和加密密钥。准备好[共享配置](/docs/zh-CN/a13n-service/configuration/)后，在不同容器里分别启动：

```sh
a13n-service --config service.toml run --role control
a13n-service --config service.toml run --role worker
```

| 组件       | 职责                                                     | 验证方法                                                       |
| ---------- | -------------------------------------------------------- | -------------------------------------------------------------- |
| Control    | API、Console、服务端推送事件和后台巡检                   | 客户端能通过预定的公开地址访问，事件流断开后可以重连。         |
| Worker     | 持有租约，通过 Harness 执行任务                          | 工作进程能访问模型和选定的执行环境。健康检查接口只在内网开放。 |
| PostgreSQL | 记录输入分配、当前执行尝试、已提交的检查点指针和最终结果 | 接手的工作进程看到的是同一份已提交状态。                       |
| 对象存储   | 存放检查点内容、对话记录、附件和 Skill 包                | 每个副本都能读取数据库引用的对象。                             |
| Redis      | 唤醒工作进程、传递实时进度                               | 分开监控实时服务降级和持久化数据读取故障。                     |

增加 Worker 会提高系统能同时发起的模型调用和沙箱操作数量，扩容前要核对供应商配额和执行环境容量。增加 Control 副本解决的是另一类问题：接收更多请求、维持更多客户端长连接。

## 工作进程退出后，谁来接手同一次 Run

一次逻辑执行称为 **Run**。某个工作进程拿到租约、负责推进这次执行，称为一次 **Attempt**。以普通文本任务为例，[执行协议](/docs/zh-CN/a13n-service/architecture/)把过程分为四步：

1. **接收。** Run 可以启动时，Service 为它分配输入，固定 Agent 版本和执行设置。
2. **领取。** 工作进程取得可续期的租约，释放数据库连接，再去调用模型。
3. **执行。** 工作进程用新的对象键上传检查点，再用一个短事务核对当前 Attempt，更新 PostgreSQL 里的检查点指针。
4. **收尾。** Service 记录执行结果、已消费的输入和截至此时的用量。

如果工作进程在上传完成后、指针更新前崩溃，恢复时仍以上一个检查点为准。旧 Attempt 即使迟一步写回，也无法再推进指针。[Service 恢复测试](https://github.com/converge-ai-labs/agent-foundation/blob/80d2c7622d5308aa0997dc0929d93f547c26972e/packages/a13n-service/tests/test_runs.py#L319-L370)模拟了模型调用期间的崩溃，检查同一次 Run 最终是否完成，以及两次 Attempt 的记录是否分别为首次执行（`initial`）失败、恢复执行（`recovery`）成功。

这套机制保护的是对话历史。进程退出时，外部工单系统可能已经收到了创建请求。给创建工单的操作单独分配一个稳定的业务键，遇到结果不明的写入，重试前先去工单系统查询。即使换了 Attempt，这个业务键也要保持不变。

| 中断情况                     | 以什么记录为准                    | 恢复动作                                                |
| ---------------------------- | --------------------------------- | ------------------------------------------------------- |
| 检查点已上传，指针更新未提交 | PostgreSQL 中已提交的检查点指针   | 租约到期后，由符合条件的新 Attempt 从已提交检查点继续。 |
| 外部写入结果不明             | 外部系统按稳定业务键记录的结果    | 重试前先查询实际结果，各次 Attempt 使用同一个键。       |
| 客户端进度流断开             | 新的会话快照和已持久化的 Run 条目 | 重连后重建实时画面，读取断开期间已结束 Run 的存档条目。 |

## 分开管理人员登录、应用访问和工具凭据

人员登录和授权使用 [OIDC 与基于角色的访问控制](/docs/zh-CN/a13n-service/identity/)。在身份提供方登记部署的回调地址，把身份声明映射到角色，再用普通用户账号测试。组织授权覆盖组织下的所有工作空间，与工作空间授权叠加。即使在某个工作空间分配了权限较少的角色，用户从组织获得的权限也仍然有效。

只需要提交任务的应用，可以在工作空间里创建 `runner` 角色的服务账号，把 API 密钥留在后端。`builder` 可以修改 agent 定义和供应商配置，`admin` 还可以管理成员和密钥。验证应用密钥时，既要确认能运行 agent，也要确认管理操作会被拒绝。

三类凭据应分别保管：应用调用 Service 的密钥、承担推理费用的模型供应商凭据，以及工具访问上游系统所需的凭据。轮换应用密钥时，后两条连接应当照常工作。

## 控制出站访问和开销

Service 默认要求供应商、MCP 和 Webhook 地址使用 HTTPS。可信的内部服务如果必须使用 HTTP，就在[出站请求设置](/docs/zh-CN/a13n-service/configuration/#outbound-requests)中精确放行它的源地址。沙箱里的命令走另一条网络路径，要在[执行环境](/docs/zh-CN/environments/)或网络边界上配置策略，再从实际运行代码的地方验证。满足条件的 Linux 部署可以用 [Envd](/docs/zh-CN/a13n-envd/) 控制出站访问。

在 **Insights → Usage → Budgets** 中，可以按工作空间、agent 或服务账号设置每日或每月的美元预算或 token 上限，并指定时区和重置时间。选择**仅通知**，达到上限后仍可接收新任务；选择**拦截并通知**，已记录的用量达到上限时就会拦截新的执行。

假设一批任务在预算重置前同时提交，已经获准执行的任务可能让最终用量越过上限。美元预算也只统计价格已知的请求。未计价用量要单独看，并按[预算与监控指南](/docs/zh-CN/a13n-service/monitoring/)把告警发给有权处理的团队。

## 决定下一次会话能读到什么

检查点用来恢复当前任务，[Memory Space](/docs/zh-CN/a13n-service/memory/) 则把选定的知识带进其他对话。以客服工作流为例，团队通用的升级处理规程放在 `global/`，单个案例的笔记放在 `sessions/{session_id}/`。普通 Run 能看到共享文件和自己所在会话的笔记。自动整理流程能跨会话读取内容，启用前应先核对它的访问范围。

只查规程的 agent 先给只读权限，负责维护规程的工作流再给写权限。默认每次都会加载 `global/MEMORY.md`，适合放简短的索引，指向具体规程。测试时，给两个会话分别安排不同的样例工单号，检查每次回答实际读到了哪些记忆文件。

## 接入后端，演练恢复

在**接入应用**中获取 Service 地址和 Agent ID。[SDK](/docs/zh-CN/a13n-service/sdks/) 支持 Python、TypeScript、Go 和 Rust。选择[直接调用 HTTP API](/docs/zh-CN/a13n-service/connect-application/) 时，把请求键、Thread ID、收件箱条目 ID 和 Run ID 一起存入应用的业务记录。

- 向 `POST /api/v1/threads` 提交第一条输入。响应丢失时，沿用原请求体和 `Idempotency-Key` 重试。
- 等收件箱条目变为 `consumed`，取出 `assigned_run_id`，用 `GET /api/v1/runs/{run_id}` 查询结果。如果状态是 `waiting`，需要补充决策或工具结果。用新的请求键提交答复，再跟踪后续 Run。
- 用实时事件流展示进度。客户端断线重连后，先读取已经保存的结果，再决定是否需要提供重新提交的选项。

升级之前，在隔离环境中一起恢复 PostgreSQL、对象存储和加密密钥。读一段旧对话，打开里面引用的附件，再验证一条测试用的供应商连接。三项检查分别覆盖备份的不同部分。

默认情况下，`control` 和 `all` 在 PostgreSQL 咨询锁的保护下执行数据库迁移，`worker` 不负责迁移。如果改用独立迁移任务，就在提供服务的副本上关闭 `database.auto_migrate`，先执行迁移任务。[运维指南](/docs/zh-CN/a13n-service/operations/)列出了就绪检查、优雅停机的等待时间和发布顺序。把中断 Run 的测试也纳入演练，就能验证上线过程中任务被打断后，用户能否接着做完手头的工作。

团队需要自己维护哪些基础设施？[Claude Managed Agents 与 a13n Service](/blog/zh-CN/claude-managed-agents-vs-a13n-service/)对比了不同部署方式下谁负责运行工作进程、保存历史记录。如果应用已经负责这两件事，也可以考虑直接[嵌入 a13n Harness](/docs/zh-CN/a13n-harness/)。
