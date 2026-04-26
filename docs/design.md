# L-code
L-code是一款纯python的轻量级code agent, 其支持以下特性:
- provider-agnoistic
- sub-agent
- TUI
- client-server架构
- traceable
- skill support

## 技术栈
- llm-lite
- OpenTelemetry
- Textual

## 架构设计
系统采用client-server架构，前端TUI和后端sever进行rpc通信


## 工具设计
- bash: 执行bash工具
- read: 读取文件
- glob: 按glob模式搜索文件路径
- grep: 按正则搜索文件内容
- edit: 基于精确文本匹配做替换
- write: 直接写入整个文件内容
- task: 委派子Agent
- skill: 加载某个skill的完整说明

## 上下文设计

每个 session 独立构造上下文。上下文由 system message 和 message history 两部分组成。

### System Message 构成

system message 由多个区块按固定顺序拼接，每轮重新构建：

1. base system prompt — 定义 L-code 通用行为约束
2. agent role definition — 从 `prompts/agents/{agent_type}.txt` 加载，缺失时使用内置 fallback
3. environment — 模型、工作目录、平台、日期等运行环境信息
4. tool descriptions — 当前 agent 可见的工具名称、描述和 JSON schema
5. AGENTS.md memory — 每轮从 workspace 重新读取
6. visible skills index — 可见 skill 的名称、描述和文件预览（不含完整 SKILL.md）
7. compaction summary — 如果当前 session 存在活跃压缩摘要，注入此区块

区块 1-6 由 `SystemPromptBuilder` 生成。区块 7 在 compaction 触发后由消息历史组装器注入。

### Message History 组装

message history 是符合 provider 协议的消息列表，包含：

- 用户消息（`role: user`）
- 助手消息（`role: assistant`），包含文本和/或 tool_calls
- 工具结果消息（`role: tool`），包含工具执行的输出
- 压缩摘要消息（如有，作为 system 或 user 消息注入历史开头）
- 子任务完成摘要（作为 system 或 user 消息注入最近上下文）

消息历史组装规则：

- tool call 和对应的 tool result 必须按原始顺序出现
- 压缩后的历史：compaction summary 替换被压缩的旧消息
- 子任务摘要：每个已完成子任务的结构化结果作为一条消息注入
- token 估算用于 compaction 触发判断，优先使用 provider 返回的 usage 数据，fallback 使用字符级估算

### 上下文传递流程

每轮 AgentLoop 执行时：

1. 检查是否需要 compaction → 如需压缩，生成摘要并替换旧历史
2. 重新读取 AGENTS.md
3. 注入 visible skills index
4. 构建 system message（区块 1-7）
5. 组装完整 message history（含压缩摘要、子任务摘要、tool 历史）
6. 将 system message + message history + 当前用户输入发送给模型
7. 模型流式输出 → 遇到完整 tool call 立即调度执行
8. 工具执行完成后，将 tool result 追加到 message history
9. 如模型 finish_reason 为 tool_calls，回到步骤 6 继续调用模型
10. 模型输出纯文本或正常结束时，完成本轮

### 关键约束

- system prompt 只放元数据和索引，不放完整文件内容或完整 SKILL.md
- compaction summary 只记录摘要、开放任务、重要文件、约束，不记录完整对话
- 每轮重新读取 AGENTS.md 和 role definition txt，不跨轮缓存
- 跨线程不传递完整 prompt 内容，只传递 hash/size/preview 用于 trace

## 上下文压缩
采用多轮压缩机制：
**裁剪**
在每轮循环之后异步执行
  - 逻辑
    - 从最新消息向回遍历，跳过最近2轮用户对话
    - 对每个已完成的tool输出估算token数目
    - 累积直到超过`PRUNE_PROTECT(40k)`的保护区间
    - 超出保护区的的工具被标记
    - 对于被标记的工具，其输出被替换为`[old tool result content cleared]`

**全量压缩**
基于上一轮的输出token, 进行压缩操作，需要使用LLM



- 在AgentLoop中根据模型的上一轮输出token数来判断是否要进行压缩操作
- 当判断需要进行压缩时，产生压缩事件，在下一轮AgentLoop中进行消费

## agent设计
默认只有一个主Agent
支持以下类型的sub-agent
- explore: 负责探索整个代码库的结构
- general: 通用agent, 可以执行读、写任务
- compacton: 负责上下文压缩



## 权限设计
完全不考虑权限设计

## 记忆系统
包含四个部分：
- 指令文件(AGNETS.md)
- 




