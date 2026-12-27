---
title: 运行环境与项目
description: 组织多根目录代码项目，在 Full Control 与 Envd 操作系统沙箱间切换，并将远程 Envd 设备绑定到 Harness UI。
---

**环境**决定智能体在哪里读写文件和执行命令；**项目**用于归类对话，并提供默认工作目录与初始配置。

## 选择运行环境

在项目目录中以任意一种执行模式启动 Harness UI：

```console tab="Full Control"
a13n-harness-ui --environment-mode full-control
```

```console tab="Sandbox"
a13n-harness-ui --environment-mode sandbox
```

- 在 TUI 中使用 `/environment`，或在 WebUI 输入框打开「对话选项 → 环境」，切换后续轮次的运行模式。
- 使用 `--environment-profile <id>` 选择自定义配置集（通过 `a13n-harness-ui environment list --format json` 查看）。

多个目录或设备上可能有同名文件。告诉智能体要操作哪个目录或设备，例如“读取 `data` 上的 `reports/june.csv`，复制到 `build` 上的 `input.csv`”。智能体按挂载别名选择目标，即使使用绝对路径也一样。只有当 Harness UI 能确认文件在本机的位置时，WebUI 工具卡片才会提供「在主机上打开」操作。

## 执行权限

| 内置配置集            | 运行时与权限范围                                     |
| --------------------- | ---------------------------------------------------- |
| `environment-native`  | 直接以宿主机账号运行（无需 Envd 守护进程）           |
| `environment-envd`    | 通过本地 Envd 以 Full Control 运行（关闭计算机使用） |
| `environment-desktop` | 通过本地 Envd 以 Full Control 运行并启用计算机使用   |
| `environment-sandbox` | Envd 操作系统沙箱隔离文件与进程（继承宿主机网络）    |

- 「完全控制」继承当前终端的 `PATH`、已导出环境变量与账号权限。在普通的本地完全控制 Thread 中，文件工具和 Shell 的初始工作目录可以使用绝对路径和 `..`，访问该账号有权访问的路径；没有 Project 时，也可以从 Thread 临时目录出发。显式读取会跟随符号链接。请优先从工作目录入手，并遵守用户指定的任务范围。禁用 Agent 的 Shell 或要求审核 Shell 命令，并不会限制文件工具可到达的路径。需要强制限制文件系统访问时，请选择 Sandbox。
- 「沙箱」将写入限制在项目根目录与线程 `tmp/` 内；Linux 与 macOS 同时限制读取，Windows（实验性 MXC）限制写入但允许较宽的本地读取。沙箱启动失败时，先按错误提示修复环境再重试。各平台边界详见 [Envd 隔离](../a13n-envd/isolation.md)。

### 管理本地 envd

在「设置 → 环境 → 本地运行时」（或通过 CLI）安装、启动、检查或停止 Sandbox 与本地计算机使用所需的托管 Envd：

```console
a13n-harness-ui environment status
a13n-harness-ui environment check --profile environment-envd
a13n-harness-ui environment configure --profile environment-envd
```

如需启用本地计算机使用，在「设置 → 环境」开启「桌面功能」，重启 Harness UI 后在宿主机执行「检查权限」。

## 项目文件参考

如需管理多个目录或复用默认配置，在根配置旁创建 `projects/work.yaml`：

```yaml title="projects/work.yaml"
schema_version: "1"
kind: project
id: project-work
name: Work
position: 0
roots:
  - path: /absolute/path/to/code
  - path: /absolute/path/to/notes
```

运行 `a13n-harness-ui config validate` 校验。首个目录同时作为 TUI 的启动入口与默认工作目录。

### 新对话默认值

在项目文件中添加 `defaults`（或在 WebUI 的「项目设置」中编辑）：

```yaml
defaults:
  agent: agent-reviewer
  environment_profile: environment-native
  harness_plugins: []
  environment_run_extensions: []
  mcp_servers: []
```

新对话优先级：显式启动/界面选择 → 项目默认值 → 智能体默认值 → 根 YAML 默认值。已有对话可点击「应用项目默认设置」更新。

## 添加设备绑定

通过 Envd 接入另一台计算机，让智能体直接操作远程文件与命令。

### 连接并批准 Envd

1. 在要连接的电脑上[安装 Envd](../a13n-envd/installation.md)，确保能在终端通过 `PATH` 找到 `a13n-envd`。用这台电脑能访问的 HTTPS 地址打开 WebUI。向导会使用当前地址，命令里的 `localhost` 指向执行命令的电脑。
2. 打开「设置 → 环境 → 设备」，点击「连接设备」。也可以从「对话选项 → 环境」进入。选择设备终端和需要的权限，然后点击「复制命令」。
3. 在设备上运行命令，保持终端开启。核对 WebUI 和终端显示的验证码，一致后点击「批准设备」。
4. 看到「设备在线」后，在设置中点击「完成」，或在环境编辑器中点击「选择目录」。如需访问文件，选择工作目录和「允许的操作」，再保存环境。如果只用浏览器，直接开启设备旁的「浏览器」即可。

| 向导选项        | 命令授予的权限                                                                                                                                              |
| --------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 执行 Shell 命令 | `A13N_ENVD_FULL_CONTROL=1` 允许以设备用户身份在沙箱外执行命令。只需访问文件时，保持关闭。                                                                   |
| 浏览器控制      | `--browser auto` 优先连接已有浏览器；找不到调试端口时，改用独立配置。可通过「浏览器渠道」选择其他浏览器。详见[设备浏览器](host-browser.md#device-browser)。 |
| 高级 → 桌面控制 | `--computer-use true` 允许查看和操作桌面。请在设备上授予桌面权限。截图可能会发给模型并保存到对话历史中。                                                    |

如需让电脑在远程工作期间照常自动睡眠，请在命令末尾加上 `--keep-awake off`。详见[远程工作期间的自动睡眠](../a13n-envd/configuration.md#idle-sleep-during-remote-work)。

**重启后重新连接：** 再次运行原命令，保留环境变量和权限参数。Envd 会复用已保存的凭据。设备重启后，下一轮运行可以新建 Envd 会话。重试之前的命令前，请先检查上次的执行结果。

**连接多个主机：** 每台主机分别启动一个进程，用 `--instance` 区分设备身份，用 `--host` 给保存的连接命名。例如，重新连接第一台主机时，运行 `a13n-envd connect work --instance office`。

```console
a13n-envd connect https://work.example.com --instance office --host work
a13n-envd connect https://home.example.com --instance personal --host home
```

已有 HTTP 或反向 WebSocket 连接时，选择「手动连接」，或在 `devices/*.yaml` 中使用凭据引用。详见 [Envd 连接设置](../a13n-envd/configuration.md#connect-to-harness-ui)。

### 撤销设备

打开「设置 → 环境 → 设备」，点击「撤销」即可吊销凭据并断开设备连接。要移除保存的配置，请先清除默认设置和项目中的引用，再点击「移除」。文件仍保存在设备上。

## 自定义环境配置集

在 `extensions/*.yaml` 中定义自定义配置集（包含 `schema_version: "1"`、`kind: environment_profile`、`id` 与 `name`），即可接入云沙箱提供方（Docker、E2B、Modal、Daytona、Vercel、Sprites）或自定义 Envd 出站与隔离策略。各提供方配方见[运行环境概览](../environments/index.md)。
