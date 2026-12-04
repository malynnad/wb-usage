---
name: wb-usage
description: 查看本机 WorkBuddy 会话的 token 用量、上下文占用、耗时分解与 credit 花费（非官方，对标 dsh-context 的本地用量统计）。当用户问「用了多少 token」「上下文还剩多少/会不会压缩」「这轮为什么这么慢」「花了我多少 credit」「看下用量统计/做个用量面板」时使用。
description_zh: "WorkBuddy 本地用量统计：token、上下文占用、耗时分解、credit"
description_en: "Local WorkBuddy usage analytics: tokens, context usage, latency breakdown, credits (unofficial)"
version: 1.4.0
display_name: "用量统计"
display_name_en: "Usage Analytics"
author: "DannyLam"
allowed-tools: Bash,Read
visibility: "public"
---

# 用量统计（wb-usage） v1.4.0

读取本机 WorkBuddy 的会话落盘数据，产出 token / 上下文 / 耗时 / credit 统计。**只读、不联网、不修改任何会话数据。**

非官方工具：解析的是应用内部文件格式（无公开文档），WorkBuddy 改版可能导致字段失效。

脚本：`~/.workbuddy/skills/wb-usage/scripts/usage.py`（纯标准库，python3 直接跑）

作者：DannyLam · 与小窝（WorkBuddy AI 搭档）协作完成

## 何时用哪条命令

| 用户诉求 | 命令 |
|---|---|
| 「用了多少 token / 最近用了多少 / 花了多少 credit」 | `python3 usage.py summary --days 7` |
| 「这个会话现在什么情况 / 上下文占多少」 | `python3 usage.py live` |
| 「打开面板 / 我要看实时曲线」 | `python3 usage.py serve --port 8787 --open` |
| 「发我一份报告 / 快照」 | `python3 usage.py export -o <路径>` |
| 「在终端里挂一行实时状态」 | `python3 usage.py watch` |

补充参数：
- `--days N`：统计窗口（summary），默认 7
- `--session <id 前缀>`：指定会话，默认取最近活跃的会话
- `--json`：输出原始 JSON（需要二次加工时用）
- `--ctx-size N`：覆盖上下文窗口上限（DB 缺失时用）
- `--bundle N`：`export` 时内置多少个可切换会话，默认 10；设 0 只带当前会话
- `--redact`：`export` 时隐去本地路径、会话标题与提问原文（对外分享/截图时用）

`serve` 是常驻进程，必须用后台方式启动；`export` 产出单文件 HTML，双击即开、可发人（内置 30 天趋势 + 近期 10 个会话，7/30 天切换与会话切换都在本地完成，不依赖后端）。

## 指标口径（回答用户时要说清楚）

- **上下文占用**：读 `workbuddy.db` 的 `session_usage.used/size`，是应用自己算的实时值；DB 无记录时回落到「最后一步的 prompt token」。
- **累计 token**：把每一步模型调用的 `prompt_tokens` 累加，属**计费口径**——每一步都会重发上下文，所以数值远大于上下文体积。不要把它说成"上下文大小"。
- **缓存命中率**：`prompt_cache_hit_tokens / prompt_tokens`，通常 95% 以上属正常；单步骤降说明该步缓存未命中（通常伴随 credit 变贵）。
- **credit**：`rawUsage.credit` 累加；缺失时回落到 `credit-usage` 事件。
- **耗时**：面板 KPI 用「各轮合计」（真实干活时间），并另标「跨 N 天」——会话隔天接着聊时首末时间差能到几百小时，不能当耗时用。轮次耗时 = 用户消息 → 该轮最后一条记录；模型耗时 = 上一个工具结果/用户消息 → 本次模型调用；工具耗时 = `function_call` → `function_call_result`；其余归"其他"。

## 汇报格式

`summary` 的输出已经排好版，直接引用即可，**不要贴 JSON**。若用户问的是某个具体现象（哪一轮慢、工具耗时），跑 `live --json` 后只摘相关字段，用一两句话给结论 + 数字。

## 数据源

- `~/.workbuddy/projects/<项目编码>/<sessionId>.jsonl`：逐步 `rawUsage`、时间戳、工具调用与结果
- `~/.workbuddy/workbuddy.db`：`sessions`（标题、模型、上下文窗口）、`session_usage`（实时占用、credit）
- 聚合缓存：`~/.cache/wb-usage/sessions-cache.json`（按 mtime+size 失效；删掉即全量重算，全量约 1.5 秒）

## 两个必须知道的解析细节

1. **标题以数据库为准**。jsonl 里的 `ai-title` 只在会话早期写一次，用户之后重命名写的是 `sessions.custom_title`，不会回写日志。优先级：`custom_title` > `title` > `ai-title`。
2. **同一 session id 可能存在于多个项目目录**（切换/移动工作区时留下新旧两份，内容是新旧前缀关系）。按 mtime 保留最新一份，否则这段对话会被算两遍——实测过 7.9% 的虚高。

## 已知限制

- 这一版 WorkBuddy 没有 Claude Code 那种 `statusLine` 配置项（bundle 里只有 HTTP 的 status line），所以**没有常驻状态栏**；替代品是 `serve`（图形面板）和 `watch`（终端单行）。
- 会话被删除、jsonl 被清理后统计会随之减少；历史只覆盖本机现存文件。
- 子代理（subagent）的 token 计入所属主会话的步骤里，不单列。
- 面板的「按模型 / 近期会话」固定按近 30 天聚合，「用量趋势」可切 7/30 天。
- 快照只内置近期 10 个会话，更早的点开会提示「未包含在快照中」；要全带就加大 `--bundle`。
- 仅在 macOS + WorkBuddy 2.176.0 实测；Linux 理论上一致（纯标准库 + stdlib sqlite3），未实机验证。
