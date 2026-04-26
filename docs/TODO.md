# L-code TODO

基于 [`docs/design_ai.md`](/root/projects/l-code/docs/design_ai.md) 与当前实现的差异整理。目标是把现有 prototype 推进到设计文档定义的 MVP runtime。

## P0 核心闭环

- [x] 将真正的上下文构建接入模型输入
  - 现状：模型只收到 `system_prompt + 当前 user_input`
  - 缺口：`message_history`、`tool_history`、`child_session_summaries`、`compaction_summary` 没有参与后续推理
  - 相关文件：
    - [src/lcode/agent/loop.py](/root/projects/l-code/src/lcode/agent/loop.py:147)
    - [src/lcode/context/builder.py](/root/projects/l-code/src/lcode/context/builder.py:75)
  - 验收：
    - 多轮对话能引用前一轮内容
    - tool result 会进入下一次模型调用上下文
    - child task summary 和 compaction summary 会参与后续推理

- [x] 把 `AgentLoop` 改成真正的多步 model-tool-model 闭环
  - 现状：工具执行后不会继续把结果喂回模型
  - 缺口：没有形成完整 agent loop
  - 相关文件：
    - [src/lcode/agent/loop.py](/root/projects/l-code/src/lcode/agent/loop.py:49)
  - 验收：
    - 同一 turn 内可多次发生 `model -> tool -> model`
    - turn 结束条件清晰：模型明确 completed / failed / cancelled

- [x] `tool_call_ready` 到达后立即调度工具
  - 现状：先缓存到 `pending_tool_calls`，在后续 `message_delta` 或 `completed` 时才 flush
  - 缺口：不符合设计文档的流式工具执行语义
  - 相关文件：
    - [src/lcode/agent/loop.py](/root/projects/l-code/src/lcode/agent/loop.py:152)
  - 验收：
    - 一旦工具名和参数完整，就触发调度
    - 不依赖 assistant 文本是否继续输出

- [x] 补全 LiteLLM 多 tool call 的流式适配
  - 现状：`_ready_tool_call()` 只返回第一个 tool call
  - 缺口：多个 tool call 会丢失
  - 相关文件：
    - [src/lcode/models/client.py](/root/projects/l-code/src/lcode/models/client.py:194)
  - 验收：
    - 同一轮中多个 tool call 都能被产出
    - 保留原始顺序
    - 覆盖 `tool_call_delta`、`tool_call_ready`、parse failure 场景

## P1 运行时语义

- [x] 实现 readonly 工具真实并发执行
  - 现状：调度器只做批处理分组，批内仍串行执行
  - 缺口：没有实现设计要求的并发 readonly 调度
  - 相关文件：
    - [src/lcode/tools/scheduler.py](/root/projects/l-code/src/lcode/tools/scheduler.py:18)
    - [src/lcode/agent/loop.py](/root/projects/l-code/src/lcode/agent/loop.py:233)
  - 验收：
    - 连续 readonly 工具可并发
    - side effect 工具保持串行
    - tool result 仍按原始 tool call 顺序写入 history

- [x] 将 `task` 改成真正的后台 child session
  - 现状：parent turn 结束后同步 drain pending subagents
  - 缺口：不是后台运行，主 agent 无法和 child session 真正解耦
  - 相关文件：
    - [src/lcode/service/runtime.py](/root/projects/l-code/src/lcode/service/runtime.py:112)
    - [src/lcode/subagents/manager.py](/root/projects/l-code/src/lcode/subagents/manager.py:24)
  - 验收：
    - parent turn 完成不依赖 child task 完成
    - child session 事件持续独立流向 TUI
    - parent 只在 child 完成时收到结构化 summary

- [ ] 把 compaction 改成真实 child session + compaction agent
  - 现状：只是直接调用 `build_compaction_summary()`，child session 仅存在于事件层
  - 缺口：没有真正运行 compaction agent，也没有无工具 child runtime
  - 相关文件：
    - [src/lcode/agent/loop.py](/root/projects/l-code/src/lcode/agent/loop.py:308)
    - [src/lcode/context/compaction.py](/root/projects/l-code/src/lcode/context/compaction.py:24)
  - 验收：
    - compaction session 真实存在并执行
    - compaction agent 无工具可用
    - compaction 结果为结构化 summary，而不是原文拼接
  - 当前进展：
    - compaction child session 已真实创建，并带有 child history/status/event flow
    - 仍然使用本地摘要函数，尚未升级为独立 compaction agent

- [x] 让 compaction summary 真正进入后续上下文
  - 现状：summary 只保存在 `session.context`
  - 缺口：后续 prompt 未引用
  - 相关文件：
    - [src/lcode/agent/loop.py](/root/projects/l-code/src/lcode/agent/loop.py:345)
  - 验收：
    - 历史折叠后，后续模型调用使用 active compaction summary + recent history

- [x] 让 child session summary 真正进入 parent 的后续上下文
  - 现状：summary 已写入 `session.context["child_session_summaries"]`
  - 缺口：未参与 prompt 组装
  - 相关文件：
    - [src/lcode/service/runtime.py](/root/projects/l-code/src/lcode/service/runtime.py:182)
  - 验收：
    - parent 后续 turn 能基于子任务摘要继续工作

## P1 协议与事件

- [x] 补齐 prompt/context 相关运行时事件
  - 缺口事件：
    - `prompt_built`
    - `prompt_role_loaded`
    - `environment_injected`
    - `tool_descriptions_injected`
  - 现状：只有 `memory_loaded` 和 `skill_index_injected`
  - 相关文件：
    - [src/lcode/agent/loop.py](/root/projects/l-code/src/lcode/agent/loop.py:60)
  - 验收：
    - TUI 和 trace 都能关联 prompt 构建过程
    - 默认只记录 hash/size/count，不记录完整大内容

- [ ] 补齐缺失的 session/task 事件
  - 缺口事件：
    - `session_status_changed` 已有，但 `session_ended`、`task_event`、`task_cancelled` 等未完整落地
  - 相关文件：
    - [src/lcode/events.py](/root/projects/l-code/src/lcode/events.py:10)
    - [src/lcode/service/runtime.py](/root/projects/l-code/src/lcode/service/runtime.py:70)
  - 验收：
    - 事件集合与设计文档基本一致
    - turn/session/task 生命周期能完整被 UI 和 trace 观察到
  - 当前进展：
    - child session 的 `session_ended` 已接入 completed/failed/compaction 路径
    - `task_cancelled`、更完整的 `task_event` 等仍未落地

- [ ] 真正使用 `turn_id` / `parent_event_id`
  - 现状：DTO 字段存在，但流程中几乎未传播
  - 相关文件：
    - [src/lcode/events.py](/root/projects/l-code/src/lcode/events.py:17)
  - 验收：
    - 同一 turn 的事件可被稳定关联
    - tool/task 相关事件可追溯到父事件
  - 当前进展：
    - `turn_id` 已在普通 turn 事件与 turn span 中传播
    - 工具 started -> output/completed 的 `parent_event_id` 已接入
    - `parent_event_id` 尚未系统覆盖 task/compaction 等事件链

## P1 工具系统

- [ ] 对齐 `ToolRegistry` 协议与设计
  - 现状：只有 `register / list_tools / call`
  - 缺口：
    - `call(tool_name, args, tool_context)`
    - session policy / trace policy 元数据
  - 相关文件：
    - [src/lcode/tools/base.py](/root/projects/l-code/src/lcode/tools/base.py:17)
  - 验收：
    - tool handler 可拿到 session 上下文和执行策略
    - registry 接口与设计文档一致
  - 当前进展：
    - `call(tool_name, args, tool_context)` 已接入
    - session policy / trace policy 元数据尚未补齐

- [ ] 收紧 skill 工具接口，和设计文档保持一致
  - 现状：`skill(action=list|load, name?)`
  - 目标：system prompt 负责注入 index，工具主要负责按名加载
  - 相关文件：
    - [src/lcode/tools/builtin.py](/root/projects/l-code/src/lcode/tools/builtin.py:80)
  - 验收：
    - 对外协议更简单
    - 不把 `skill` 退化成通用目录读取工具

- [ ] 完善工具错误语义
  - 现状：
    - `bash` 非零退出仍 `ok=True`，这一点符合文档
    - 但 `read/glob/grep/skill/edit/write/task` 的错误分类不够统一
  - 相关文件：
    - [src/lcode/tools/base.py](/root/projects/l-code/src/lcode/tools/base.py:55)
    - [src/lcode/tools/builtin.py](/root/projects/l-code/src/lcode/tools/builtin.py:121)
  - 验收：
    - tool result 错误结构统一
    - 文档中的工具错误策略在测试中可验证

## P2 TUI 与交互

- [ ] 补后台 task 状态展示
  - 现状：只有 session tree 和 transcript
  - 相关文件：
    - [src/lcode/tui/app.py](/root/projects/l-code/src/lcode/tui/app.py:70)
    - [src/lcode/tui/state.py](/root/projects/l-code/src/lcode/tui/state.py:22)
  - 验收：
    - 能清楚看到后台 task 的 started/running/completed/failed 状态

- [ ] 优化 child session 展示语义
  - 现状：
    - compaction 默认折叠
    - explore/general child session 直接显示 transcript
  - 目标：
    - explore/general 默认可见，但细节可折叠
    - compaction 只显示摘要状态行
  - 验收：
    - session tree 更接近设计文档描述

- [ ] 增加 cancel 交互
  - 现状：runtime 有命令接口，但 TUI 没有操作入口
  - 相关文件：
    - [src/lcode/tui/app.py](/root/projects/l-code/src/lcode/tui/app.py:97)
    - [src/lcode/service/bridge.py](/root/projects/l-code/src/lcode/service/bridge.py:10)
  - 验收：
    - 可以取消 turn
    - 可以取消 child session
    - UI 能看到 cancelled 状态

## P2 错误处理与状态机

- [ ] 落地 `RuntimeErrorEvent`，统一错误模型
  - 现状：结构定义了，但主流程未使用
  - 相关文件：
    - [src/lcode/events.py](/root/projects/l-code/src/lcode/events.py:53)
  - 验收：
    - `model_error / tool_error / session_error / system_error` 有稳定映射
    - 错误事件具备 recoverable/source/details

- [ ] 让 `cancel_turn` / `cancel_session` 真正中断运行时
  - 现状：只是发事件或改状态，不会中断模型、工具或 child runtime
  - 相关文件：
    - [src/lcode/service/runtime.py](/root/projects/l-code/src/lcode/service/runtime.py:217)
  - 验收：
    - 正在执行的 turn 可被停止
    - child session 可被取消
    - cancel 被视为正常状态而不是 error

- [ ] 明确 session / turn / task 状态机
  - 现状：有状态枚举，但 turn 状态没有独立建模
  - 相关文件：
    - [src/lcode/agent/sessions.py](/root/projects/l-code/src/lcode/agent/sessions.py:19)
  - 验收：
    - turn 至少覆盖 `started / streaming_model / running_tools / compacting / completed / failed / cancelled`
    - 状态迁移有测试保护

## P2 Tracing

- [ ] 补全 trace attribute 与 span events
  - 现状：session/turn/model/tool/compaction 已有基础 tracing
  - 缺口：
    - `turn.id`
    - `task.status_changed`
    - prompt/context 构建过程事件
    - 更稳定的 task/session 状态记录
  - 相关文件：
    - [src/lcode/tracing/manager.py](/root/projects/l-code/src/lcode/tracing/manager.py:62)
    - [src/lcode/service/runtime.py](/root/projects/l-code/src/lcode/service/runtime.py:94)
  - 验收：
    - 主要运行时阶段都能在 trace 中完整追踪
    - 继续遵守“不默认写完整 prompt / 文件内容 / SKILL.md”约束
  - 当前进展：
    - `turn.id`
    - prompt/context 构建过程事件
    - 已接入
    - `task.status_changed` 和更完整的 task/session 状态记录尚未补齐

## 测试补全

- [x] 为多轮上下文构建补测试
- [x] 为 model-tool-model 闭环补测试
- [x] 为多 tool call stream 补测试
- [x] 为 readonly 并发与顺序提交补测试
- [x] 为后台 sub-agent 补测试
- [ ] 为真实 compaction child session 补测试
- [ ] 为 cancel 语义补测试
- [ ] 为错误分型和传播补测试
- [ ] 为 TUI task 状态与折叠行为补测试

## 建议实施顺序

1. 先补上下文构建与多步 AgentLoop
2. 再修 ModelClient 多 tool call 和立即调度
3. 再做后台 sub-agent 与真实 compaction
4. 然后补工具并发、事件协议、状态机
5. 最后完善 TUI 与 tracing 细节

## 完成标准

- [x] session 具备真实多轮上下文
- [x] tool result 能驱动同一 turn 内的后续模型推理
- [ ] child session 真正后台运行
- [ ] compaction 是真实 child session，而不是本地占位函数
- [ ] RuntimeEvent 与 trace 能完整描述 turn/session/task 生命周期
- [ ] TUI 可清晰观察 session tree、后台 task、compaction 与取消状态
