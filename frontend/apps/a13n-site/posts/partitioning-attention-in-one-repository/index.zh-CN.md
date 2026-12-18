---
title: 用 a13n 开发 a13n（二）：自动管理 agent 的注意力
description: 仓库级开发同时包含长周期契约与高流失构建状态。Harness UI 的 Coordinator 通过调度独立根 Thread、响应式唤醒与自动打回闭环，让变更在进入人工评审前先收敛到仓库契约。
date: '2026-12-15'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

在生产代码仓库里推进一项实质性变更，会同时产生两类寿命截然不同的信息。用户的核心意图、`spec/` 中的系统契约、`DEVELOPMENT.md` 规定的职责归属与兼容性边界，从第一个设计问题一直到最终核验 PR 都必须保持有效；而文件检索记录、被否决的候选草稿、代码生成日志、编译器报错和反复重试的测试输出，只在排查当下的几分钟里关键，问题一解就变成纯粹的噪音。

一旦这两类信息挤在同一个缺乏管理的注意力预算里，agent 开发循环就会失稳。把代码探索、跨包实现、报错调试和自我审查塞进同一段长对话，高频涌入的工具输出会不断冲淡顶层架构约束；反过来，如果靠人手动开几个窗口分别对话，工程师自己就退化成了消息总线——在窗口之间搬运结论、盯着哪边跑完了、再把一轮轮修改意见贴回去。

[用 a13n 开发 a13n](/blog/zh-CN/building-a13n-with-a13n/) 介绍了我们在仓库外层的协作与治理循环：公开的 Issue 承载问题分析与设计结论，`spec/` 和 `DEVELOPMENT.md` 为人工编写与 agent 生成的代码提供同一套评判基线，`MAINTAINERS.md` 按架构边界路由 PR 评审。在那篇文章的流程图里，从 Issue 达成共识到提交 PR 之间的全过程被收在一个方框内——负责人选择趁手的工具与 agent 完成实现和检查。

这一篇拆开那个方框内部的控制机制。当 `agent-foundation` 仓库同时在 `.worktrees/` 下并行推进几十项变更时，我们用 [Harness UI](/docs/zh-CN/a13n-harness-ui/) 的 Coordinator 模式配合 `coordinate-pair-design` 与 `coordinate-worktree-pr`，把 agent 的注意力本身当作受运行时管理的资源。正如[按需注入 Skill](/blog/zh-CN/just-in-time-skill-injection/) 把庞杂的操作手册留在提示词之外、直到具体工具执行前才精准交付，Coordinator 模式按决策层级把工作拆进独立的对话历史，让不同模型各自聚焦当前阶段真正需要的抽象层，自动驱动契约设计、隔离实现、独立审查与打回返工走向收敛。

## 为什么单一上下文撑不住完整开发闭环

长周期编码任务失准，常被简单归咎于模型推理能力不足或上下文窗口不够大，仿佛只要扩充窗口或开启历史压缩就能解决。上下文压缩解决的是「同一项持续任务的容量上限」，但它保留的是**单一视角下的连续承诺**：压缩后的摘要依然继承了写代码那段对话的拆解框架、沉没成本和自我合理化路径。一个上下文花了三十轮工具调用才让跨语言构建跑通，紧接着让它在同一段历史里审查自己的代码，极易陷入自审锚定——模型优先确认最后那次修复有没有让报错消失，而真正需要追问的往往是第三轮选错的抽象边界。

单个 Run 内部的内联子 agent（inline subagent）解决的是更局部的隔离。父 agent 可以把一次只读代码检索或局部检查委派给子 agent，避免原始文件全文撑爆主提示词，整个调用仍嵌套在父 Run 的单次生命周期内等待返回。而完整的仓库交付横跨多轮方案辩驳、隔离工作树中的长耗时构建验证、与设计过程解耦的对抗式契约审查、多轮定向返工，以及推送后的 CI 跟进。

| 执行组织方式                       | 对话历史与先验视角                                     | 构建与重试噪音隔离                               | 文件系统与分支隔离                                        | 人的介入位置                               |
| ---------------------------------- | ------------------------------------------------------ | ------------------------------------------------ | --------------------------------------------------------- | ------------------------------------------ |
| 单一长 Thread（配合上下文压缩）    | 单条线性历史；摘要保留既有实现假设与自审锚定           | 编译报错与测试重试同 `spec/` 长期契约争夺注意力  | 需在同一循环内自行维护，主工作区易被顺手污染              | 路由成本低，越往后越容易偏离架构边界       |
| 父 Run + 内联子 agent              | 受限子上下文嵌套在单次父 Run 的调用树内                | 只读检索噪音不进父上下文，写入与验证仍在同一主线 | 默认共用父 Run 绑定的活动 Environment 挂载                | 绑定在单轮执行的生命周期内                 |
| Coordinator + 受管根 worker Thread | 扁平独立的根级对话历史；新开 Thread 天然具备零锚定视角 | 编译诊断与重试永久封闭在对应 worker 历史内部     | 按任务建立 `.worktrees/<task>` 独立分支并通过资源链接追踪 | 仅在产品取舍分叉、越权操作或核验交付时介入 |

把职责拆进多条独立根 Thread 要想真正自动收敛，需要两个前提同时成立。第一，仓库自身必须具备客观的收敛基准——`spec/` 中已接受的架构契约、`DEVELOPMENT.md` 明确的职责单一归属原则，以及 `CONTRIBUTING.md` 可执行的验证门禁——让多 agent 围绕可证伪的工程不变量收敛，而不是在主观偏好上空转。第二，运行时必须接管分派、隔离、唤醒与打回路由，把人的注意力解放出来，专门处理产品方向与架构裁决。

## Coordinator 运行时：扁平 Thread 与响应式唤醒

![Coordinator 把设计、执行和独立审查分给不同的 worker。审查发现的问题回到原工作树，修正后再核验 PR。](attention-stage.svg "图 1. Coordinator 持有目标与仓库基线，向受管根 worker 分派有界任务说明。靛色表示契约上下文，灰色短线表示线程内的工具与构建输出，黑色方块表示经核验的证据。")

在 Harness UI 中，`coordinator` 是绑定在某个 Project 下的独立根 Thread 持久角色，可以在新建时直接声明，也可以由空闲的普通项目 Thread 单向升级而来；同一个 Project 内允许多个 Coordinator 并行推进不同主线。当 Coordinator 调用 `create_worker` 时，Harness UI 会在同一 Project 下创建一条独立的受管根 Thread（`role="worker"`，`parent_thread_id=null`），并通过不可变的 `coordinator_thread_id` 将归属关系固定下来。

### 非对称可见性与固化角色配置

这套拓扑刻意保持**单层扁平、不可递归**：worker 不能再升级为 Coordinator，不能继续创建新的根 Thread，也不能查看或横向发消息给兄弟 worker 与项目里的其他独立对话。自由网状通信的多 agent 群聊（peer-to-peer swarm）在工程仓库里很容易引发横向上下文污染与责任稀释——某个节点的试探性猜测被旁路节点当成既定需求，互相确认礼貌回执白白消耗 token，最后没有任何一个上下文对最终合入标准负总责。

Harness UI 在 `thread_capability` 层直接用权限边界固化星型控制结构：

- **受限发现与分页调阅：** Coordinator 调用 `list_threads` 只返回自己名下的受管 worker，绝不暴露项目内其他独立根 Thread；调用 `get_thread` 可以查阅自身与所属 worker 的持久化历史，并受统一的输出披露预算保护——超长 diff 或执行记录自动转入可按需翻页的披露文件，不会一次性冲垮 Coordinator 的上下文。
- **单向上报通道：** 对受管 worker 而言，`coordinator_thread_id` 是 `send_thread_message` 唯一合法的目标地址。worker 在授权范围内自主推进，遇到阻塞、契约歧义或完成候选构建时一律向所属 Coordinator 汇报，不直接调用 `ask_user_question` 打断用户。
- **按 Run 固化的异构模型组合：** 每次 Run 在准入时都会把生效的 Agent、Model、思考强度与 Environment 绑定快照固化到 `current_run`（与供下一轮使用的 `next_run` 配置分离）。在 Project 允许的 `agent_creation` 策略范围内，Coordinator 可以按认知姿态为不同阶段挑选异构模型——例如由 `Gemini 4 Carbon` 担任 Coordinator 把握问题边界、UI 质感与全局综合，用 `GPT-6.3 Astra` 承担对抗式方案推敲与契约审查，把高吞吐的跨包编码与验证交给 `GPT-6.2 Sol`。

由于 worker 之间不存在横向旁路，Coordinator 天然成为上下文蒸馏闸门。三轮设计推敲收敛出接口契约后，传给实现 worker 的只有敲定的不变量、目标路径和验收方法，此前被证伪的分支推演全部留在设计 Thread 里。

### 零上下文等待与下一轮缓冲唤醒

如果协调者在派活之后还得挂着轮询循环刷 `get_thread`，或者用 shell `sleep` 硬等 worker 编译 Rust、跑集成测试，异步多 Thread 架构在成本和稳定性上都会立刻崩塌。Harness UI 中，`create_worker` 与 `send_thread_message` 的返回回执只代表**任务已准入受理**，从不阻塞等待对方执行完毕。

结束当前回合前，Coordinator 会把精简的任务台账——谁负责哪项工作、上次核实到了哪一步、当前卡点与下一道门禁——记录到跨回合持久化的 Bot Note，并通过 `link_thread_resource` 把活动工作树路径与 PR 链接登记到 `<thread-links>` 运行时块（即便后续触发上下文压缩，资源标识也能从持久化链接重新投影）。只要手头没有其他独立工作，Coordinator 立即结束当前 Run。接下来 worker 调用四五十次文件、终端或浏览器工具期间，Coordinator 处于完全静止状态，零 token 消耗，也不占用活动模型会话。

跨 Thread 的推进依靠 `auto_followup` 事件驱动唤醒：

1. **空闲直启与活动实时注入（steer）：** 当受管 worker 主动发回汇报消息，或其当前 Run 进入终态结算（`completed`、`failed`、`cancelled` 或 `suspended`）时，Host 会尝试直接启动空闲的 Coordinator，或向正在运行的 Coordinator 实时注入引导。
2. **有界下一轮缓冲队列（next-Run follow-up buffer）：** 如果 Coordinator 正处于活跃回合且无法实时接收引导（例如外部 ACP agent 正在执行工具链），Harness UI 会在进程内缓冲区为当前回执暂存最多 64 条 FIFO 跨 Thread 显式消息，以及每个 worker 回执合并后的一条生命周期通知。一旦 Coordinator 当前回合正常结算完成，Host 立即将缓冲消息与结算通知打包准入下一次跟进 Run；若当前回执因取消、失败或挂起而终止，绑定在该回执上的待决缓冲会一并丢弃，避免在异常状态上触发幽灵跟进。
3. **先核验结果、按需静默收尾：** 结算通知只告诉 Coordinator「某个 worker 停下来了」，绝不等同于「任务成功了」。唤醒后 Coordinator 必须通过 `get_thread` 核对保存下来的真实产出并更新台账；如果某条滞后到达的结算通知对应的报告早已在上一轮整合完毕、无需再向用户输出重复进展，Coordinator 直接调用 `finish_silently` 静默结束该回合。

人的注意力受到同等保护。`post_to_inbox` 仅向 Coordinator 和普通根对话开放，对所有 worker 屏蔽，从根源上杜绝四个子任务弹四条碎片通知。只有当真正出现产品范围分叉、越过既定授权边界，或产出了经核验的阶段性成果时，Coordinator 才会向 Inbox 投递一条独立摘要（`needs_human`、`milestone` 或 `result`），并在需要结构化决策时调用 `ask_user_question_async`，让不依赖该决定的其他支线继续推进。

## 一次变更里的三种注意力姿态

围绕同一座代码仓库，Coordinator 模式把原本挤作一团的提示词拆成三种截然不同的注意力姿态——动代码前的机制证伪、双重隔离下的高密执行，以及零历史包袱的契约审查——每一种姿态都锚定在明确的仓库产物上。

### 动代码前先证伪机制

单 agent 的「先规划后执行」很容易滑向实现偏见：模型一旦写出第一版看似合理的方案，后续推理就会本能地替这套方案辩护，以便尽快开始改代码。`coordinate-pair-design` 在任何实现分支创建之前，先用两条对话之间的张力把「问题定义」与「机制证伪」拆开。

Coordinator 拉起一个持续多轮的设计搭档 worker（`GPT-6.3 Astra`），首条任务说明严格区分**用户已拍板的约束与非目标**和**Coordinator 自己的初步设想**。这一区分给了 `Astra` 明确的质疑空间：守住目标，推翻机制。双方不空谈抽象优劣，每一轮都必须拿 `spec/` 原文、真实调用链和能让候选方案失效的反例说话；静态阅读不足以确认关键未知项时，就在临时目录做最小隔离验证，主检出目录始终维持 `0 dirty files`。

以仓库 `.worktrees/envd-screen-stream` 中正在推进的跨语言桌面实时预览需求为例：人需要实时观看沙箱桌面，与此同时 agent 仍要在同一会话里执行屏幕交互。最省事的做法是用定时器循环调用现成的截图接口 `computer.observe`。顺着会话契约往回追就会发现致命冲突：每次 `computer.observe` 都会分配一个把图像像素与显示器几何尺寸绑定起来的指针观察 ID，而每个会话只用环形缓冲区保留最近 16 个槽位。旁观者只要打开实时画面几秒钟，就会把 16 个槽位全部刷掉，导致 agent 手里刚选好坐标、正准备传给 `computer.click` 或 `computer.zoom` 的观察 ID 当场失效。

经过两轮 `send_thread_message` 往返核对，Coordinator 抽查关键代码路径、砍掉过度复杂的传输设想，与 `Astra` 收敛出一条可直接转化为断言的契约：`computer.open_screen_stream` 只在打开时返回一次 `FileReaderHandle` 与显示器初始尺寸，后续通过既有 EIP 传输通道连续发送带 32 字节 `ESF1` 帧头的 JPEG 记录，**全程消耗零个指针观察槽位**（包括静止桌面满 5 秒的保活刷新），并由传输通道的 credit 确认机制天然反压采集端。直到下游实现者无需猜测就能写出接口和反证测试，设计阶段才算收敛。

### 把对话隔离与工作树隔离拆开

`create_worker` 刻意只创建独立对话根，不顺带自动创建 Git 检出目录。对话隔离与文件系统隔离解决的是正交问题：设计搭档和只读审查者只需要在既有代码上拥有干净的推理视角，而并发写入者则需要物理隔离的工作树，避免源码编辑、重新生成的协议绑定和测试产物互相踩踏。

进入 `coordinate-worktree-pr` 后，Coordinator 把收敛后的契约、兼容性边界、`CONTRIBUTING.md` 要求的验证范围以及明确的**发布前停止点**（stop point）交给一个实现 worker（`GPT-6.2 Sol`）。`Sol` 先执行 `git fetch origin`，直接基于最新拉取的 `origin/main` 在 `.worktrees/<task>` 下切出独立任务分支、记录起始 SHA，避免继承本地 `main` 可能存在的滞后提交或未提交改动，并把依赖同步、代码生成与构建检查严格限制在该工作树内部；Coordinator 随即通过 `link_thread_resource(kind="worktree")` 绑定路径。在 `agent-foundation` 仓库里，Rust Envd 协议演进、Service 数据库迁移、Harness UI 交互改造与版本发布分支常年有几十个 `.worktrees/*` 并行共存，彼此既无需 `git stash`，也不会串改环境。

在 `.worktrees/envd-screen-stream` 内部，`Sol` 的对话历史专门用来消化那些一旦外溢就会污染全局判断的实现细节：对齐 `crates/a13n-envd` 中 macOS、Windows 与 X11 三套原生采集路径，通过 `64×36` 缩略采样跳过静止画面的冗余缩放与 JPEG 编码，重新生成 Protobuf 描述符，并在 stdio、HTTP 与反向 WebSocket 三种传输载体上调通 Python `_FrameDecoder` 面对第 11 字节帧头截断、第 34 字节载荷切分与粘包时的状态机。每一条编译诊断和失败断言完整保留在 `Sol` 的连续上下文里，能直接支撑它的下一次定位修复，同时保证 Coordinator 的上下文里一条构建噪音也没有。

### 还原完整候选变更，再用新历史审查

默认授权下，实现 worker 在本地验证通过后必须停在提交与推送之前。此时候选变更以什么形态交回 Coordinator，直接决定了后续审查是真能抓出漏洞，还是对着残缺补丁走过场。

在屏幕流工作树的实际开发过程中，`git status --short` 一度包含三行未跟踪路径：

```text
?? crates/a13n-envd/src/computer/screen.rs
?? packages/a13n-envd-client/a13n_envd_client/screen_stream.py
?? packages/a13n-envd-client/tests/eip/test_screen_stream.py
```

如果只交接一份 `git diff HEAD`，补丁里能看到新增的 Protobuf RPC 定义、守护进程入口和模块导出，却唯独漏掉了 Rust 端帧生产者、Python 端帧解码器以及把两端串起来的集成测试。按照 `coordinate-worktree-pr` 的交接契约，完整的待审候选必须同时还原工作区全貌：起始 `origin/main` SHA、`git status --short -uall`、已跟踪文件差异、所有拟发布新文件的完整内容，以及实际运行的验证命令与通过、失败或跳过的真实结果。

拿到完整候选后，面对跨模块或高风险改动，Coordinator 会拉起**第二个只读的 `GPT-6.3 Astra` worker**——模型能力与设计搭档相同，对话历史则是全新的空白根 Thread。把原先参与设计的那个 Thread 改个名叫「审查者」并不能获得独立视角，因为那段历史刚刚花了几轮篇幅论证这套方案为什么合理。全新历史配合「从契约和反证测试倒着往实现读」的顺序，能立刻把注意力钉在最脆弱的边界上：在屏幕流案例中，审查者先看测试是否在屏幕流开启期间填满 16 个观察槽位、用最早的观察 ID 点击、等静止画面触发 5 秒刷新后再拿同一个最早 ID 执行局部 `zoom`——由此顺藤摸瓜排查每一条可能偷偷分配槽位，或在打开流中途取消时泄漏唯一读取句柄的代码路径。

## 用自动打回与发布核验维持仓库秩序

在 AI 编码速度下，大量局部能跑通测试的补丁一旦偏离全局不变量，代码库就会迅速腐化：在两个调用方各写一份重复兼容逻辑却不去收敛规则真正所属的模块、改了运行时行为却把 `spec/` 或双语 `docs/` 留在原地、顺手夹带无关文件，或是声称通过了根本没跑过的验证门禁。Coordinator 保持未受污染的顶层上下文，核心职责就是在变更变成公开 PR 之前守住这些仓库级秩序。

审查 worker 返回的发现属于咨询性证据。Coordinator 会亲自对照真实代码与 `DEVELOPMENT.md` 逐条核实——过滤掉脱离当前需求的防御性过度设计或顺手重构建议——只把确认成立的契约违例发回**同一个 `Sol` Thread 与原工作树**，附带被破坏的规则、文件位置及证明修复生效所需的检查项。遇到前端页面或交互动画打磨，Coordinator 会直接在 Host 浏览器中打开实际渲染页面检查视觉层级与状态切换：既可以把具体问题发回 worker，也可以在确认 worker 处于 `inactive` 空闲态、严格维持「同一时刻单一写入者」的前提下完成轻量视觉微调，再交回 worker 跑完整构建验证。让同一条实现 Thread 守住同一条任务分支，既保留了返工所需的局部上下文，又让验收标准在整个收敛循环中纹丝不动。

当候选变更通过契约审查与本地验证、且用户授权覆盖发布阶段后，仍由同一个 worker 按 `commit-push-pr` 暂存目标路径、提交、推送分支、上传原生界面截图证据并创建或更新 PR。收敛闭环在 PR 开出后还要经过 Coordinator 对远端真实状态的最后一道核验：

- **版本一致性核对：** 确认目标仓库、base 与 head 分支无误，核验远端 `head` SHA 与刚刚审过并跑通验证的工作树内容完全一致；如果提交钩子、格式化工具或分支同步改写了文件内容，受影响的行为审查与验证必须重跑。
- **如实陈述与工作区洁净度：** 对照 `.github/pull_request_template.md` 核查 Conventional Commit 标题、标签、核对清单勾选状态与实际执行过的验证命令是否严格相符，确认没有任何临时产物或敏感内容混入提交。
- **单一主线持续跟进：** 读取该提交上的 `gh pr checks` 初始状态，并通过 `link_thread_resource(kind="url")` 登记 PR 链接。后续无论是 CI 报错还是人类维护者的评审意见，都会继续路由回同一个 `Sol` worker 与原工作树闭环处理，直至获准合并并安全回收本地工作树。

每天在 `agent-foundation` 里用这套方式开发 a13n，真实痛点又源源不断地反哺回 Harness UI 的运行时设计：多任务并行催生了 `thread_capability` 的扁平受管可见性边界，避免轮询空转催生了 `auto_followup` 与下一轮结算缓冲队列，对抗上下文压缩丢失路径催生了持久化的 `<thread-links>`，防止通知轰炸催生了仅对顶层开放的 `Inbox`。`spec/` 里的共享契约与 `DEVELOPMENT.md` 的工程准则定义了仓库应当收敛到哪里；Coordinator 模式则提供了自动化的注意力控制回路，在把变更一步步推向收敛的同时，把人的注意力留给真正需要维护者拍板的架构与产品判断。
