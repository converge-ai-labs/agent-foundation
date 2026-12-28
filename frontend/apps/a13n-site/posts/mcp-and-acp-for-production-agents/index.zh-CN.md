---
title: 生产环境里的 Agent 如何配合使用 MCP 和 ACP
description: 用 Python 写一个 MCP 服务，沿着 stdio 和 Streamable HTTP 两条路径看工具名和 OAuth 凭据如何生效，再用 Agent Client Protocol 接入外部编程 Agent。
date: '2026-12-18'
authors: [a13n team]
---

开发者想让编程 Agent 查一次构建失败的原因。Agent 得拿到构建日志、读源码，还得能跑测试。下个月团队打算换个编程 Agent，谁也不想再给每个 CLI 配一遍构建系统的凭据。这层集成该放在哪儿？

把构建查询做成 **Model Context Protocol（MCP）** 服务，让宿主通过 **Agent Client Protocol（ACP）** 接入编程 Agent。区分两者有个简单办法：看谁来决定下一步。MCP 工具接到具体请求，返回查询结果；ACP Agent 接到任务，自行决定怎么查，随时向客户端报告进展。同一个进程可以既是 ACP Agent，又是 MCP 客户端。

## 先跑通一次看得见结果的调用

MCP 服务可以把操作做成工具，也可以把数据作为资源，供客户端按 URI 读取。测试报告有固定地址，适合做成资源；要按提交号查对应的报告，就得传参数，做成工具更方便。还要看客户端把哪些接口开放给模型。比如宿主只转发函数工具时，就需要提供一个可调用的查询函数。

下面用 Python 写一个小型 MCP 服务。样例里特意放了两次构建记录。即使当前用户都能看到，也能从结果看出客户端传对了提交号没有。

```python title="builds.py"
from fastmcp import FastMCP

server = FastMCP("builds")
reports = {"c17": "build 81: passed", "c18": "build 82: test_export failed"}


@server.tool
def search(commit: str) -> str:
    """Find the build report for an exact commit identifier."""
    return reports.get(commit, "No matching build")


if __name__ == "__main__":
    server.run(transport="stdio", show_banner=False)
```

装好 FastMCP 后，配置 [Harness UI 的 MCP 客户端](/docs/zh-CN/a13n-harness-ui/mcp/)，让它启动脚本。把示例里的两个路径换成该环境中 Python 解释器和脚本的绝对路径。宿主会启动子进程，通过标准输入和标准输出收发协议消息。

```yaml title="mcp/builds.yaml"
schema_version: "2"
kind: mcp_server
id: mcp-builds
name: Build reports
transport:
  command: /absolute/path/to/python
  arguments: [/absolute/path/to/builds.py]
expose_roots: false
tools: [search]
```

在对话设置里选中 `mcp-builds`，让 Agent 查 `c18` 的构建记录。展开工具调用，核对传入的参数是 `c18`，返回值是 `build 82: test_export failed`。再试一个不存在的提交号。要是模型查不到记录就拿最近一次构建来补，分析得再像回事，查的也是别人的代码。

## 从发现到调用，跟着工具名走一遍

再接入一个工单系统，两个服务都提供 `search`。客户端可以分别用 `tools/list` 列出工具。接下来，宿主要让模型分得清这两个同名工具，还要把 `tools/call` 发回正确的服务。

在 Harness UI 中，上面的查询工具有三种写法：

| 配置位置                       | 工具名                  | 用途                   |
| ------------------------------ | ----------------------- | ---------------------- |
| 服务的 `tools`                 | `search`                | 选择构建服务发布的原名 |
| Agent 的 `tools`，使用默认前缀 | `builds_search`         | 指定模型看到的工具名   |
| 工具权限规则                   | `mcp/mcp-builds/search` | 指明要授权的服务和操作 |

自定义 `tool_prefix` 会改变模型看到的名字。如果把工具归到名为 `builds` 的 Tool Search 分组，组名会取代自动前缀，Agent 的允许列表就得写 `builds__search`。重新分组后要是找不到工具，依次核对服务返回的列表、Agent 的允许列表和权限规则。前缀解决重名问题，权限规则决定调用能否放行。

## 把连接换成 Streamable HTTP

多个宿主都要查同一份构建索引时，可以把查询做成远程 Streamable HTTP MCP 服务。服务端负责运行进程、访问构建数据，宿主管理客户端连接。在嵌入 [Harness](/docs/zh-CN/a13n-harness/) 的 Python 应用里，下面这段声明从已有服务中选出 `search` 工具：

```python
from a13n_harness import AgentSpec

spec = AgentSpec.from_dict({
    "capabilities": [{
        "MCP": {
            "id": "builds",
            "url": "https://builds.example.com/mcp",
            "local": True,
            "native": False,
            "allowed_tools": ["search"],
        }
    }]
})
```

这里的 `local` 指**由谁发起调用**。Harness 在本地运行客户端，请求发往远程服务。每次执行的身份不同时，可以用 [ContextualMCP](/docs/zh-CN/a13n-harness/mcp/) 从当前上下文生成请求头。只有身份和请求头都相同，才能跨次复用已打开的客户端。验收时找一条只有账号甲能读的构建记录，先用甲查再用乙查，然后反过来测一遍。只按 URL 缓存客户端的错误很容易在这里暴露。

### 分清 Service 的两个连接方向

如果 agent 跑在 [Service](/docs/zh-CN/a13n-service/) 上，把构建服务注册为[出站连接](/docs/zh-CN/a13n-service/tools/)。根据服务端支持的方式，需要用户在浏览器里授权时选 OAuth 授权码流程，机器间访问可选客户端凭据流程。Service 会加密保存连接凭据和令牌。`mcp_headers` 用来携带线程级的非敏感信息。通过 `connection_tools` 把连接挂到 agent 上并配置权限；工具多时，可以启用 `tool_search` 按需加载参数定义。

反过来，运维人员也可以用 MCP 客户端访问 [Service 自身的管理接口](/docs/zh-CN/a13n-service/mcp/)。地址是 `/api/v1/mcp/`，凭据是工作空间 API 密钥。这把密钥决定能在 Service 里做什么，构建连接上的 OAuth 授权决定能查哪些构建。构建系统的授权过期，换工作空间密钥解决不了问题。

## 把排查过程交给编程 Agent

在 [Harness UI](/docs/zh-CN/a13n-harness-ui/) 里添加一个[外部 ACP Agent](/docs/zh-CN/a13n-harness-ui/agents-and-subagents/)。这时，Harness UI 是客户端，负责建立会话、发送任务、展示进度。外部运行时可以自行决定先比较 `c17` 和 `c18`，再看代码差异，最后缩小测试范围。如果由编辑器启动 `a13n-harness-ui acp`，[双方的角色就换了](/docs/zh-CN/a13n-harness-ui/agent-client-protocol/)：编辑器是客户端，Harness UI 提供 Agent。

两套协议在 `harness-host` 这座 MCP 桥上接起来。建立会话时，外部 Agent 就能看到宿主准备好的工具。真正发起调用时，必须有正在处理的任务；宿主会按当前这次执行的权限重新检查工具，必要时先走审批。所以，会话刚建立时缓存下来的工具名，下一轮未必还能调用。

还要查清另一条执行路径。本地启动的 ACP 程序运行在 Full Control 宿主上，除了桥接专用的两个变量，它会继承宿主的环境变量。如果 CLI 自带 shell 或凭据，就能在桥外执行操作。这里只运行可信程序，别把构建密钥留在子进程能继承的环境里。授权前，先弄清[命令到底在哪儿运行](/blog/zh-CN/where-agents-run-their-commands/)。

## 每次只换一边，验证边界

先固定构建服务，换两个编程 Agent 分别排查 `c18`。它们跑的测试可以不同，重点比对请求里的提交号、调用身份和返回的构建编号。再固定 Agent，撤掉该身份读取这条构建记录的权限。确认下一次查询确实失败，Agent 也明确指出缺了哪条证据。做完这两次测试，就知道排查流程里哪些部分可以独立替换了。

[MCP、Agent Skills 与 ACP：如何选择边界](/blog/zh-CN/mcp-vs-skills-vs-acp/)把这两种协议边界与 `SKILL.md` 中的操作规程放在一起比较。
