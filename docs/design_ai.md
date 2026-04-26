# L-code AI Design

L-code 是一款本地单机 TUI code agent。第一版目标是构建一个协议清晰、可追踪、可扩展的本地 agent runtime，而不是远程多用户平台。

## 1. MVP 边界

第一版必须包含：

- 本地单进程双线程架构：TUI thread 和 server/runtime thread。
- `AgentService` 协议边界：即使第一版是 in-process，也通过 command/event DTO 通信。
- session tree：主 Agent 和每个 sub-agent 都有独立 session、上下文、历史和 UI state。
- 统一事件流：TUI 实时渲染所有 session 的 `RuntimeEvent`。
- 基于 `litellm` 的 `ModelClient`：L-code 内部协议隔离 provider 细节。
- stream 模式下，模型一旦产生完整可执行的 tool call，就立即调度工具。
- `ToolRegistry` 实现 `bash/read/glob/grep/edit/write/task/skill`。
- 工具调度：只读工具可并发，副作用工具串行，tool result 按原始顺序提交。
- `task` 工具创建后台 child session。
- `skill` 两阶段机制：system message 注入可见 skill index，按需加载完整 `SKILL.md`、目录和最多 10 个文件列表。
- 每轮前重新读取 `AGENTS.md`。
- 根据上一轮输出 token 预测触发 compaction。
- compaction 使用 child session，无工具，只读上下文。
- OpenTelemetry 作为唯一持久 trace，默认本地文件 exporter，可配置 OTLP exporter。
- TUI 支持 session tree 展示、后台 task 状态和 compaction 折叠显示。

第一版明确不做：

- 远程 server 或多进程 RPC。
- 多用户 session。
- 权限安全系统。
- skill 安装或 marketplace。
- MCP。
- sub-agent 跨进程或远程执行。
- console trace exporter 默认输出。
- 将完整 prompt、完整文件内容或完整 `SKILL.md` 默认写入 trace。
- 每个 sub-agent 一个系统线程。

## 2. 总体架构

L-code 第一版运行在一个进程内，但分为两个线程：

```text
Main Process
  ├─ TUI Thread
  │    └─ Textual app / input / rendering
  └─ Server Thread
       └─ async runtime / sessions / agent loops / tools / tracing
```

逻辑模块：

```text
lcode/
  tui/              # Textual UI
  service/          # AgentService protocol + in-process adapter
  agent/            # AgentLoop, turn orchestration, model/tool decision
  tools/            # built-in tools + registry
  subagents/        # async child session runtime
  context/          # memory, context building, compaction
  tracing/          # OpenTelemetry setup and helpers
  models/           # ModelClient wrapping litellm
  skills/           # discovery and SKILL.md loader
```

TUI thread 不直接访问 AgentLoop 或 session state。TUI 只发送 command DTO，server thread 只返回 runtime event DTO。

```text
TUI -> Server:
  start_session / run_turn / cancel_turn / cancel_session / load_skill / shutdown

Server -> TUI:
  session_created / session_started / turn_started / model_delta
  tool_call_started / tool_call_output / tool_call_completed
  child_session_created / task_started / task_completed
  compaction_started / compaction_completed / turn_completed / error
```

所有跨线程数据必须是可序列化 DTO，不能跨线程传递 live object、Textual widget、span object 或 LLM stream。

## 3. Session Tree

`Session` 是运行时一级实体。每个 agent 都运行在自己的 session 中：

```text
Root Session
  └─ Main Agent
       ├─ Child Session: explore task
       │    └─ Explore Agent
       ├─ Child Session: general task
       │    └─ General Agent
       └─ Child Session: compaction task
            └─ Compaction Agent
```

每个 session 独立拥有：

- `session_id`
- `parent_session_id`
- `root_session_id`
- `agent_type`: `main | explore | general | compaction`
- `context`
- `message_history`
- `tool_history`
- `runtime_state`
- `ui_state`
- OpenTelemetry trace/span context
- `status`: `created | running | waiting | completed | failed | cancelled`

父子关系规则：

- root session 是主 Agent 的 session。
- `task` 工具创建 child session，并启动对应 sub-agent。
- compaction 也创建 child session，但属于系统 child session，TUI 默认折叠显示。
- child session 的完整历史不直接注入 parent session。
- child session 完成后，只把结构化 result summary 写回 parent session。
- TUI 按 session tree 展示每个子 Agent 的独立输出、工具调用、状态和历史。

## 4. RuntimeEvent 协议

AgentLoop 使用事件流作为唯一运行时输出。TUI 不等待完整回合结束，而是持续消费 server thread 发来的 `RuntimeEvent`。

事件结构：

```text
RuntimeEvent
  event_id
  root_session_id
  session_id
  parent_session_id
  turn_id
  parent_event_id
  kind
  payload
  timestamp
  otel_trace_id
  otel_span_id
```

事件类型：

```text
Session events:
  session_created
  session_started
  session_status_changed
  session_ended

Turn events:
  turn_started
  memory_loaded
  skill_index_injected
  model_started
  model_delta
  model_completed
  tool_call_started
  tool_call_output
  tool_call_completed
  compaction_requested
  compaction_started
  compaction_completed
  turn_completed
  turn_failed

Task events:
  child_session_created
  task_started
  task_event
  task_completed
  task_failed
  task_cancelled

Error events:
  error
```

RuntimeEvent 用于实时 UI。OpenTelemetry 用于持久 trace。两者共享 `trace_id/span_id`，但 TUI 不依赖 OTel SDK 对象。

## 5. AgentLoop

每个 session 拥有自己的 `SessionRuntime`：

```text
SessionRuntime
  ├─ SessionState
  ├─ AgentLoop
  ├─ ContextBuilder
  ├─ ToolRegistry view
  └─ EventSink
```

一轮执行流程：

```text
1. TUI 发送 run_turn(user_input)
2. Server 创建 turn span，发 turn_started
3. 每轮前读取 AGENTS.md，发 memory_loaded
4. 注入当前 agent 可见的 skill index，发 skill_index_injected
5. 根据上一轮 output token 判断是否需要 compaction
6. 如果需要，创建 compaction child session 并生成摘要
7. 构造模型输入上下文
8. 调用 ModelClient(litellm)，流式发 model_delta
9. 模型产生完整 tool call 后，AgentLoop 立即调度工具
10. task 工具创建后台 child session，立即返回 child_session_id
11. 主 Agent 继续执行，后台 child session 事件独立流向 TUI
12. 主 Agent 完成后发 turn_completed
13. 保存本轮 token usage，用于下一轮 compaction 判断
```

后台 sub-agent 的过程事件不注入 parent session 上下文。parent session 只在 child session 完成后接收结构化 summary。

## 6. ModelClient 和 Stream 工具执行

L-code 使用 `litellm` 做 provider 抽象。L-code 内部定义稳定的 `ModelClient` 协议，业务层不直接依赖 litellm 的具体 response 类型。

接口以流式为主：

```text
ModelClient.stream(request) -> AsyncIterator[ModelEvent]
```

`ModelEvent` 类型：

```text
message_delta
tool_call_delta
tool_call_ready
usage_delta
completed
failed
```

stream 工具执行语义：

```text
ModelClient.stream()
  -> message_delta
  -> tool_call_delta
  -> tool_call_ready
       AgentLoop 根据 tool effect 调度
  -> completed
```

约束：

- `tool_call_delta` 只是参数片段，不能执行。
- 当工具名和 JSON args 已完整时，ModelClient 发 `tool_call_ready`。
- AgentLoop 收到 `tool_call_ready` 后立即调度工具，不等待整段 assistant message 完全结束。
- 工具结果进入当前 session history。
- 如果 provider 要求 assistant tool calls 完整结束后才能提交 tool result，ModelClient adapter 负责屏蔽差异。

工具按 effect 分类：

```text
readonly:
  read / glob / grep / skill

side_effect:
  bash / edit / write / task
```

调度规则：

- `readonly` 工具收到 `tool_call_ready` 后可以并发执行。
- `side_effect` 工具按出现顺序串行执行。
- 如果当前有 side_effect 工具在执行，后续 side_effect 必须排队。
- readonly 工具默认不跨过之前尚未完成的 side_effect，避免读取不确定文件状态。
- 多个连续 readonly 可以并发。
- RuntimeEvent 可以按实际完成时间发送。
- 写入 session history 并提交给模型的 tool result 必须按原始 tool call 顺序，保证 deterministic。

## 7. ToolRegistry

第一版实现所有内置工具：

```text
bash   执行 shell 命令
read   读取文件
glob   按 glob 匹配路径
grep   按正则搜索文件内容
edit   精确文本替换
write  写入完整文件
task   创建后台 child session / sub-agent
skill  discovery + 加载 SKILL.md
```

统一通过 `ToolRegistry` 暴露：

```text
ToolRegistry
  ├─ register(tool_def, handler)
  ├─ list_tools(agent_type, session_policy)
  └─ call(tool_name, args, tool_context)
```

工具定义：

```text
name
description
input_schema
output_schema
handler
available_to: main/explore/general/compaction
effect: readonly | side_effect
trace_policy
```

agent capability：

- `main`: 可用全部工具。
- `explore`: 偏只读工具，可用 `read/glob/grep/skill/bash`。
- `general`: 可用读写工具。
- `compaction`: 不允许任何工具。

这不是权限安全系统，只是 agent capability 边界。第一版不做安全权限设计。

## 8. Task 工具

`task` 工具创建后台 child session。

输入：

```text
agent_type: explore | general
prompt: string
context_refs?: list
title?: string
```

立即返回：

```json
{
  "task_id": "task_123",
  "child_session_id": "sess_child_456",
  "status": "started",
  "agent_type": "explore"
}
```

完成后写回 parent session：

```json
{
  "task_id": "task_123",
  "child_session_id": "sess_child_456",
  "status": "completed",
  "summary": "...",
  "artifacts": [],
  "error": null
}
```

规则：

- child session 有独立 context、history、tool history 和 UI state。
- child session span 挂到 parent session span 下。
- child session 事件路由到自己的 session UI。
- parent session 不接收 child session 的过程事件作为上下文。
- parent session 只接收 child session 的最终结构化 summary。

## 9. Skill 支持

skill 使用两阶段机制。

第一阶段：system message 默认注入当前 agent 可见的 skill index，而不是全文：

```text
Available skills:
- name
  description
  path
  files_preview: up to 10 files under skill directory
```

第二阶段：LLM 按需调用 `skill` 工具加载完整内容。

`skill` 工具输入：

```text
name: string
```

输出：

```text
name
description
root_path
skill_md_content
files_preview: up to 10 files
directories
```

约束：

- `skill` 工具只允许读取该 skill 根目录下内容，不能变成通用 read 工具。
- `files_preview` 最多 10 个文件。
- system message 只放 metadata，不放完整 `SKILL.md`。
- 调用 `skill` 后，完整 `SKILL.md` 作为 tool result 进入当前 session history。
- child session 有自己的 skill visibility 和加载历史。
- parent session 不继承 child session 加载过的完整 skill 内容。
- compaction 默认不可见 skills。

## 10. 上下文、记忆和压缩

每个 session 独立构造上下文。

上下文组成：

```text
system message
agent role definition
environment
tool descriptions
AGENTS.md memory
visible skills index
message history
tool history
task summaries from child sessions
compaction summary
current turn user input
```

构建顺序：

```text
1. base system prompt
2. agent role definition
3. environment
4. tool descriptions
5. AGENTS.md memory
6. visible skills index
7. active compaction summary
8. recent message/tool history
9. child session completed summaries
10. current user input
```

### System Prompt

system prompt 由多个稳定区块组成。每个区块由 `ContextBuilder` 在每轮开始前生成，最终合并为当前 session 的 system message。

```text
base system prompt
agent role definition
environment
tool descriptions
AGENTS.md memory
visible skills index
```

`base system prompt` 定义 L-code 的通用行为约束，例如：

- 作为本地 code agent 工作。
- 优先使用工具获取事实，不臆测文件内容。
- 修改文件前理解上下文。
- 遵循当前 session 的 agent capability。
- 通过 tool call 执行动作，不在自然语言中假装执行。

`agent role definition` 定义当前 agent 的角色和工作方式，并使用 txt 文件持久化。建议按 agent type 拆分：

```text
prompts/
  agents/
    main.txt
    explore.txt
    general.txt
    compaction.txt
```

加载规则：

- session 创建时根据 `agent_type` 选择对应 txt。
- 每轮构造上下文时重新读取该 txt，便于开发期调整 prompt。
- 缺失时使用内置 fallback role definition，并发出 `prompt_role_missing` event。
- role definition 内容进入 system message。
- OTel 记录 role prompt path、exists、content_hash、size，不默认记录完整内容。

`environment` 描述当前运行环境，每轮注入：

```text
environment:
  model: <display model name>
  provider_model_id: <provider>/<model-id>
  working_directory: <cwd>
  workspace_root: <workspace root>
  is_git_repo: <true|false>
  platform: <os/platform information>
  current_date: <YYYY-MM-DD>
```

字段来源：

- `model` 和 `provider_model_id` 来自当前 session 的 `ModelProfile`。
- `working_directory` 来自 session 当前 cwd。
- `workspace_root` 来自启动配置或 git/workspace 探测结果。
- `is_git_repo` 由 workspace root 或 cwd 是否位于 git repo 决定。
- `platform` 来自 Python runtime 的平台信息。
- `current_date` 使用本地系统日期，格式固定为 `YYYY-MM-DD`。

`tool descriptions` 来自 `ToolRegistry.list_tools(agent_type, session_policy)`，只包含当前 agent 可见工具的名称、描述和 JSON schema。compaction agent 不注入工具描述。

system prompt 相关事件：

```text
prompt_built
prompt_role_loaded
environment_injected
tool_descriptions_injected
skill_index_injected
```

这些事件同时映射到 OTel span events，记录 hash、size 和 count，不默认记录完整 prompt。

`AGENTS.md` 每轮前重新读取：

- 从当前 workspace 查找 `AGENTS.md`。
- 不存在则 memory 为空。
- 存在则作为本 session 的 memory 注入。
- 每次读取记录 OTel event：path、exists、content_hash、size。
- child session 也重新读取，并继承 parent 的 workspace/root 配置。

压缩触发基于上一轮输出 token，用于预测下一轮上下文压力：

```text
predicted_next_total =
  current_context_estimate_tokens + last_turn_output_tokens

if predicted_next_total >= model_context_window * threshold_ratio:
    request compaction before next turn
```

压缩流程：

```text
1. AgentLoop 在 turn start 检查是否需要压缩
2. 创建 compaction child session
3. compaction agent 只读 parent session 的上下文快照
4. compaction agent 不允许工具调用
5. 输出结构化 summary
6. parent session 替换或折叠旧历史
7. 发 compaction_completed 事件
8. 后续上下文使用 active compaction summary + recent history
```

压缩结果：

```json
{
  "summary": "长期目标、关键决策、当前状态",
  "open_tasks": [],
  "important_files": [],
  "constraints": [],
  "recent_user_intent": "",
  "discarded_range": {
    "from_turn_id": "...",
    "to_turn_id": "..."
  }
}
```

压缩只影响所属 session，不自动压缩 parent 或 child session。

## 11. OpenTelemetry Trace

L-code 第一版完全使用 OpenTelemetry 作为持久追踪底座。RuntimeEvent 只负责实时 UI，不作为长期 trace 存储格式。

所有 session 都在同一个 trace 下。child session span 挂在 parent session span 下。

```text
Trace: root_session_id
  Span: session(main)
    Span: turn
      Span: memory.load
      Span: model.call
      Span: tool.call(read)
      Span: tool.call(task)
    Span: session(explore)
      Span: turn
        Span: model.call
        Span: tool.call(grep)
    Span: session(compaction)
      Span: turn
        Span: model.call
```

span 设计：

```text
session span:
  session.id
  session.parent_id
  session.root_id
  agent.type
  workspace
  status

turn span:
  turn.id
  input.size
  output.tokens
  status

model.call span:
  provider
  model
  input.tokens
  output.tokens
  finish.reason
  stream.enabled
  duration

tool.call span:
  tool.name
  tool.call_id
  status
  duration
  args.hash
  output.size
  touched.paths

task/session span:
  task.id
  child_session.id
  agent.type
  status

compaction span:
  trigger.reason
  last_turn.output_tokens
  before.tokens_estimate
  after.tokens_estimate
  summary.hash
```

细粒度内容用 span events：

```text
model.delta
tool.stdout_chunk
tool.stderr_chunk
runtime.event_emitted
task.status_changed
memory.loaded
skill.index_injected
skill.loaded
compaction.summary_created
```

exporter：

- 默认启用本地文件 exporter，写 OTLP/JSONL 文件。
- 配置了 endpoint 时启用 OTLP exporter，可发到 Collector、Jaeger 或 Tempo。
- 不默认使用 console exporter，避免污染 TUI。

trace 内容约束：

- 不把完整 prompt、完整文件内容、完整 `SKILL.md` 默认写入 trace attribute。
- 对大内容记录 hash、size、preview。
- RuntimeEvent 携带 `trace_id/span_id`，TUI 可关联 UI 事件与 trace。
- OTel 是唯一持久追踪系统，不再设计第二套 trace log。

## 12. TUI

TUI 按 session tree 管理 UI 状态：

```text
SessionPane
  session_id
  parent_session_id
  agent_type
  title
  status
  transcript
  tool_calls
  child_sessions
  collapsed/expanded
```

推荐行为：

- root session 默认展开。
- child session 创建后在侧边栏或树中出现。
- explore/general child session 默认可见，但折叠事件细节。
- compaction session 默认折叠，只显示一行状态。
- 用户可以切换 session 查看独立历史。
- 主面板显示当前选中 session 的 transcript。
- 底部或侧边展示后台 task 状态。

取消语义：

- `cancel_turn`: 取消某个 session 当前 turn。
- `cancel_session`: 取消 child session 及其未完成 turn。
- root session 默认不被 child session 失败影响。
- child session 失败后，parent session 收到结构化 failed summary。

## 13. 错误处理和状态机

错误类型：

```text
model_error      provider/model/stream/token/tool-call parse error
tool_error       bash/read/edit/write/task/skill 执行失败
session_error    session lifecycle、取消、状态非法
system_error     队列、线程、trace exporter、未知异常
```

错误事件：

```text
error_id
session_id
turn_id
kind
message
recoverable
source
trace_id
span_id
details
```

Session 状态：

```text
created
running
waiting
completed
failed
cancelled
```

Turn 状态：

```text
started
streaming_model
running_tools
compacting
completed
failed
cancelled
```

Task/child session 状态：

```text
created
running
completed
failed
cancelled
```

错误传播规则：

- 主 session 的工具失败：把 tool error 写入 history，让模型决定是否恢复；严重错误才让 turn failed。
- child session 失败：不影响 parent session 继续运行，只向 parent 写入 failed summary。
- compaction 失败：不阻塞当前 turn，记录错误后使用未压缩上下文继续；如果上下文已超限，再让 turn failed。
- OTel exporter 失败：不影响 AgentLoop，只发 system_error 并降级到本地 buffer/文件。
- TUI 渲染错误：不能破坏 server runtime；TUI 显示错误并允许继续接收事件。
- cancel 是正常状态，不作为 error，但需要 trace event。

工具错误策略：

- `read/glob/grep/skill` 失败：返回结构化错误 tool result。
- `bash` 非零退出：作为正常 tool result，除非执行器异常。
- `edit` 精确匹配失败：作为正常 tool result，提示 no match。
- `write` IO 失败：作为 tool_error。
- `task` 创建 child session 失败：作为 tool_error。
