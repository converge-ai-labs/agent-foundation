---
title: MCP 服务器
description: 在 Harness UI 中接入 stdio 与 Streamable HTTP MCP 服务器，配置 OAuth DCR 与工具过滤，并管理宿主常驻连接与人工输入。
---

打开**设置 → 连接 → MCP 服务器**，添加或编辑模型上下文协议（MCP）服务器。为本地服务器填写命令、参数和环境变量，为 HTTP 服务器填写网址、请求头和 OAuth 设置。展开**高级**可设置服务器指令、工作区根目录、超时和工具命名。保存后，在智能体、项目或**对话选项 → 连接**中选择这台服务器。

## 添加 MCP 服务器

也可以在 `a13n-harness-ui.yaml` 同级的 `mcp/` 目录下保存 **Streamable HTTP** 或 **stdio** 配置文件，再运行 `a13n-harness-ui config validate` 校验。

[集成目录](https://a13n.dev/integrations/)提供可直接复制的 YAML 示例。[GitHub MCP 指南](https://a13n.dev/integrations/github/)提供 Bearer 令牌配置示例和只读验证步骤（均为英文）。

```yaml title="mcp/docs.yaml — Streamable HTTP 远程服务"
schema_version: "2"
kind: mcp_server
id: mcp-docs
name: Documentation service
transport:
  url: https://mcp.example.com/mcp
  init_timeout_seconds: 20
  headers:
    Authorization:
      env: DOCS_MCP_AUTHORIZATION
```

```yaml title="mcp/local.yaml — stdio 本地命令服务"
schema_version: "2"
kind: mcp_server
id: mcp-local
name: Local tools
transport:
  command: /absolute/path/to/mcp-server
  arguments: ["--readonly"]
  environment:
    API_TOKEN:
      env: LOCAL_MCP_TOKEN
```

在智能体文件 `agents/*.yaml` 中填写 `mcp_servers: [mcp-docs]`，或在项目文件中设置 `defaults.mcp_servers`。`null` 继承默认选择，`[]` 表示不启用任何服务器。`mcp/` 目录也支持包含 `mcpServers` 映射的标准客户端 JSON 文件。

## MCP 字段参考

| 字段                     | 用途                                                                                                                                   |
| ------------------------ | -------------------------------------------------------------------------------------------------------------------------------------- |
| `schema_version`、`kind` | 固定为 `"2"` 与 `mcp_server`                                                                                                           |
| `id`、`name`             | 唯一 `mcp-` 前缀 ID 与显示名称                                                                                                         |
| `transport`              | `{url, init_timeout_seconds, headers, oauth}`（HTTPS 或无请求头的本机回环 HTTP）或 `{command, arguments, environment}`（在宿主机启动） |
| `tools`                  | `null`/省略（允许全部工具，含后续新增）、`[]`（禁用全部）或 `[exact_name, ...]` 精确工具名白名单                                       |
| `tool_prefix`            | `true` 根据服务器 ID 生成前缀，也可以填入自定义前缀字符串，或设为 `false` 保留原始工具名。                                             |
| `object_ref_tools`       | 启用[对象引用传输](../a13n-harness/capabilities.md#object-reference-transport)的工具名称或通配模式列表                                 |
| `expose_roots`           | 共享 对话已保存的本地根目录。stdio 默认为 `true`，HTTP 默认为 `false`。                                                                |
| `on_error`               | MCP 连接启动失败时，`skip`（默认）跳过该服务器，`raise` 抛出启动异常。                                                                 |
| `authority`              | 服务器指令的应用方式：`operator`（默认，直连时作为系统指令）、`user`（用户上下文）或 `none`（仅作参考数据）。保存资源时省略默认值。    |

可在资源顶层或 `mcpServers` 的指定条目中设置 `authority`。在 WebUI 中编辑已有服务器时，打开 **设置 → 连接 → MCP 服务器**，选择服务器，再修改 **高级 → 服务器指令**。编辑界面不会显示已保存的凭据，工具权限保持不变。

设为 `user` 或 `none` 时，模型将工具目录视为数据，并通过本地定义门控（Definition Gate）调用工具。目标工具的标识和执行权限保持不变。若要使用由模型提供商执行的原生 MCP、显式代理 Tool Search 分组或 Live 会话，请选择 `operator`。 每次成功的门控调用占用 `tool_calls_limit` 的两个名额。审批时不能修改原始参数。

MCP Roots 通过目录名和 `file://` URI 向服务器提供对话保存的本地目录，包括未关联项目的对话目录。设备绑定的目录不在其中。修改项目只会改变新对话的默认值；要更新已有对话，请选择**应用项目默认设置**。

升级后，未设置此字段的 stdio 服务器会开始收到 Roots。若不想向某个命令服务器透露路径，请设为 `expose_roots: false`。只有信任某个 HTTP 服务器、愿意向它透露本地绝对路径时，才设为 `expose_roots: true`。该字段可写在资源顶层，也可写在 `mcpServers` 的单个服务器条目中。

### 字面量与密钥引用

打开 **设置 → 连接 → MCP 服务器**，选择要编辑的服务器。在 `transport.headers` 或 `transport.environment` 中选择**环境变量**（`{env: VAR_NAME}`），即可避免把密钥写入文件。选择**已保存的值**会将明文写入文件。保留原行即可沿用旧值，点击**替换**可更新，删除整行可移除。连接和工具选择分别保存。

## 工具名称与前缀

在 WebUI 中打开服务器的**高级 → 工具前缀**，也可以在 YAML 服务器资源或 `mcpServers` 条目中设置 `tool_prefix`。例如，`mcp-openviking` 默认把 `write` 显示为 `openviking_write`。要区分名称相近的服务器，可以自定义前缀；要保留 `write`，请选择**无前缀（原始名称）**。

| 配置位置                               | 填写的名称                                                |
| -------------------------------------- | --------------------------------------------------------- |
| 服务器的 `tools` 和 `object_ref_tools` | 服务器的原始工具名，例如 `write`。                        |
| 工具权限规则                           | 服务器 ID 和原始工具名，例如 `mcp/mcp-openviking/write`。 |
| 智能体的 `tools`                       | 模型看到的规范名称，例如 `openviking_write`。             |

工具搜索分组会取代自动前缀。在 `openviking` 组中，模型按组名和组内名称调用 `write`；智能体的 `tools` 白名单则填写 `openviking__write`。不同于组名的自定义前缀仍会保留在组内名称中；与组名相同的前缀只显示一次。

## OAuth 授权

对于支持 OAuth 动态客户端注册（DCR）的 HTTPS 服务，省略 `headers` 并配置 `transport.oauth`：

```yaml title="mcp/oauth-docs.yaml"
schema_version: "2"
kind: mcp_server
id: mcp-oauth-docs
name: OAuth documentation service
transport:
  url: https://mcp.example.com/mcp
  oauth:
    registration: dcr
    scope: read
```

在 WebUI 中打开 **设置 → 连接 → MCP 服务器**，选中该服务并点击 **连接** 完成浏览器授权（远程访问 WebUI 时，需在 `webui.allowed_origins` 中配置精确的公网 HTTPS 源并转发 `/oauth/mcp/callback`）。保存后的令牌会在共享同一数据目录的 WebUI 与 TUI 运行中自动刷新。

## 连接生命周期与协议覆盖

在**设置 → 连接 → MCP 服务器 → 高级**中调整以下选项。修改会写入 `a13n-harness-ui.yaml`：

- **由主机管理的服务器**（`mcp.host_owned_servers`）：默认每次运行单独连接。选中服务器后，多次运行可以复用同一连接。嵌入 Harness UI 时，调用 `mcp_status(thread_id)` 查看连接，调用 `close_mcp_integration(thread_id, server_id)` 断开连接。
- **协议覆盖**（`mcp.protocol_overrides`）：按服务器选择 `auto`、`legacy` 或 `2026-07-28`。
- **MCP 应用**（`webui.mcp_apps`）：启用[交互式应用](mcp-apps.md)，选择服务器，并配置沙箱的监听地址、端口和公网网址。修改后重启 Harness UI。

## 来自 MCP 服务器的人工输入

当运行中的 MCP 服务器发起表单征询（Elicitation）或 URL 确认请求时，Harness UI 会在工具 iframe 之外弹出原生 WebUI 或 TUI 交互卡片，选择 `accept`（附表单数据）、`decline` 或 `cancel` 即可继续当前调用。
