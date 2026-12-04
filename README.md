# wb-usage

**WorkBuddy 用量面板：token、上下文占用、耗时分解、credit。**

[English](README.en.md) · [更新记录](#更新记录) · [MIT License](LICENSE)

读取本机 WorkBuddy 落盘的会话数据，算出你真的花了多少 —— 不联网、不上传、不修改任何会话文件。

三种形态：命令行报告、单文件 HTML 快照、WorkBuddy 左侧栏常驻面板（见[侧边栏面板](#侧边栏面板可选)）。

> **非官方工具。** 它解析的是 WorkBuddy 应用内部的文件格式（`projects/*/*.jsonl` 与 `workbuddy.db`），这些格式没有公开文档，应用改版后字段可能失效。不是腾讯官方出品，请勿据此判断官方定价。

![面板预览](docs/preview.png)

## 它回答什么问题

| 你想知道 | 对应视图 |
|---|---|
| 这个会话上下文还剩多少？会不会被压缩？ | 顶部「上下文占用」进度条（读应用自己算的实时值，不是估算） |
| 最近一周 / 一个月花了多少 token 和 credit？ | 底部趋势图，可切 7 / 30 天 |
| 为什么这轮这么慢？是模型慢还是工具慢？ | 轮次耗时分解：蓝=模型、橙=工具、灰=其他 |
| 哪个模型最烧钱？ | 「按模型」表，含单 M token 成本 |
| 哪次会话最贵？ | 「近期会话」列表，可按 token 排序并点击切换 |
| 上下文什么时候被压缩过？ | 上下文增长曲线上的红点 |

## 安装

作为 WorkBuddy Skill 安装（推荐，装完在对话里说「看下用量统计」即可触发）：

```bash
git clone https://github.com/malynnad/wb-usage.git
cd wb-usage && bash install.sh
```

国内网络可换镜像：`git clone https://gitee.com/dannylam/wb-usage.git`（或 `https://gitcode.com/DannyLam/wb-usage`）。三端代码同步。

`install.sh` 会把技能拷到 `~/.workbuddy/skills/wb-usage/` 并做一次自检。也可以手动把仓库内容放到该目录，重启 WorkBuddy。

只想跑一下、不想装成技能：

```bash
python3 scripts/usage.py summary --days 7
```

要求：python3（macOS / 主流 Linux 自带），无第三方依赖，没有 `pip install`。

### 侧边栏面板（可选）

装成 WorkBuddy 左侧栏的一个常驻入口，不占浏览器标签，也不用起 `serve`：

```bash
bash extension/install.sh                            # 装进 /Applications/WorkBuddy.app
bash extension/install.sh /path/to/WorkBuddy.app 8   # 指定 app 路径与内置会话数（默认 8）
```

它把 `extension/` 拷到应用的 `resources/extensions/wb-usage/`，以 `bundled` 来源注册（`distribution.json` 里 `kind: "builtin"`），这条路**不校验签名**。面板本身是一个静态 iframe 页面，打开零进程、零端口。

几个需要注意的取舍：

- **面板是快照，不是实时。** 数据停留在 `export` 那一刻。要更新就重跑 `export` 覆盖 `extension/ui/index.html`，再执行一次 `install.sh`。实时数据仍走 `serve`。
- **应用更新会覆盖 `resources/extensions/`**，扩展随之消失，重跑 `install.sh` 即可。
- 往 app 包里写文件会让它的签名 seal 失效（`codesign --verify` 报 `a sealed resource is missing or invalid`）。已安装的 app 一般照常启动，但这不是零风险，介意就别装。
- 卸载：`rm -rf "/Applications/WorkBuddy.app/Contents/Resources/app.asar.unpacked/resources/extensions/wb-usage"`

`extension/ui/index.html` 是导出产物，含本机会话标题与提问原文，已被 `.gitignore` 排除；`install.sh` 发现它不存在时会用本机数据现场生成，不会把别人的会话数据带进仓库。

## 用法

```bash
S=~/.workbuddy/skills/wb-usage/scripts/usage.py

python3 $S summary --days 7            # 文本报告
python3 $S live                        # 当前会话快照
python3 $S serve --port 8787 --open    # 图形面板，2 秒刷新
python3 $S watch                       # 终端单行实时状态
python3 $S export -o usage.html        # 单文件 HTML 快照
```

参数：

| 参数 | 作用 |
|---|---|
| `--days N` | 统计窗口，`summary` 默认 7 |
| `--session <id前缀>` | 指定会话，默认取最近活跃的 |
| `--json` | 输出原始 JSON，便于二次加工 |
| `--ctx-size N` | 覆盖上下文窗口上限（数据库读不到时用） |
| `--bundle N` | `export` 内置多少个可切换会话，默认 10；`0` 只带当前会话 |
| `--redact` | `export` 时隐去本地路径、会话标题、提问原文 |

`serve` 是常驻进程，需自己后台起（例如 `nohup ... &`）。`export` 出的 HTML 是自包含的，双击能开、能直接发人，7/30 天切换与会话切换都在本地完成，不需要后端。

## 分享前请脱敏

导出的快照默认**会带**会话标题、工作区路径和提问原文。发给外部人员或当截图素材时加 `--redact`：

```bash
python3 $S export -o demo.html --redact
```

路径会变成 `~/…/<hash>`，标题变成「会话 1」「会话 2」，提问变成占位符；所有数值、模型名、工具名保持原样。

## 指标口径

这几个数字容易被误读，先说清楚：

- **累计 token 是计费口径**。每一步模型调用都会重发完整上下文，所以「200M token」不代表上下文有 200M —— 真实上下文只有几十到几百 k。两者在面板上分开显示。
- **上下文占用**取自 `workbuddy.db` 的 `session_usage.used/size`，是应用自己算的；读不到时回落到「最后一步的 prompt token」。
- **缓存命中率** = `prompt_cache_hit_tokens / prompt_tokens`，一般 95%+ 属正常；某步突然掉通常意味着该步没命中缓存，credit 会明显变贵。
- **耗时**用「各轮合计」，不是首末时间差。会话隔天接着聊时首末差能到几百小时，没有意义。轮次耗时 = 用户消息 → 该轮最后一条记录；模型耗时 = 上一个工具结果/用户消息 → 本次模型调用；工具耗时 = `function_call` → `function_call_result`；剩下归「其他」。

## 数据从哪来

| 来源 | 内容 |
|---|---|
| `~/.workbuddy/projects/<项目编码>/<sessionId>.jsonl` | 每步的 `providerData.rawUsage`（prompt / completion / 缓存命中 / thinking / credit）、毫秒时间戳、工具调用与结果 |
| `~/.workbuddy/workbuddy.db` | `sessions`（标题、模型、上下文窗口）、`session_usage`（实时占用、credit） |

聚合结果缓存在 `~/.cache/wb-usage/sessions-cache.json`，按文件 mtime+size 失效；删掉即全量重算（全量约 1.5 秒，之后约 50 ms）。

### 两个必须知道的解析细节

1. **标题以数据库为准。** jsonl 里的 `ai-title` 记录只在会话早期写一次；用户之后重命名写的是 `sessions.custom_title`，不会回写日志。优先级：`custom_title` > `title` > `ai-title`。
2. **同一 session id 可能在两个项目目录各有一份。** 切换或移动工作区时会留下新旧两份 jsonl（内容是新旧前缀关系）。按 mtime 只保留最新一份，否则这段对话会被算两遍 —— 实测虚高 7.9%。

这两条都是踩过的坑，不是理论风险。

## 已知限制

- 只统计本机现存文件，会话被删除后统计随之消失
- 子代理（subagent）的 token 计入所属主会话，不单列
- 侧边栏面板提供常驻入口，但那是**静态快照**，不自动刷新；需要实时数值用 `serve` 或 `watch`
- 「按模型」「近期会话」固定按近 30 天聚合，「用量趋势」可切 7/30 天
- 快照默认只内置近期 10 个会话（扩展安装时默认 8 个），更早的点开会提示「未包含在快照中」
- **仅在 macOS 14 + WorkBuddy 2.176.0 实测**；Linux 理论上一致（纯标准库 + stdlib sqlite3），未实机验证；Windows 未测

## 更新记录

**1.4.0**
- 新增侧边栏面板：装成 WorkBuddy 左侧栏的常驻「用量」入口，静态 iframe 加载导出的快照
- 面板的会话切换改为文档流内常驻 chips，不再依赖顶部下拉 —— 扩展 iframe 的 header 区域被宿主窗口拖拽区覆盖，浮层与原生 `<select>` 的点击都会失效
- `extension/install.sh` 支持指定 app 路径与内置会话数，缺快照时自动用本机数据生成

**1.3.0**
- 项目更名为 `wb-usage`（原名 `workbuddy-usage`），缓存目录同步为 `~/.cache/wb-usage/`
- 新增 `export --redact`：隐去本地路径、会话标题、提问原文，便于对外分享
- 补充英文 README、MIT License

**1.2.1**
- 更正作者署名（功能无变化）

**1.2.0**
- 快照内置近期 10 个会话，离线也能切换（此前点下拉框无反应）
- 会话标题改以数据库 `custom_title` 为准，重命名后立即生效
- 修复同一会话跨项目目录被重复计数（30 天口径虚高约 7.9%）
- 耗时 KPI 改用「各轮合计」，跨天另标「跨 N 天」（此前会显示 553 小时这类无意义数值）
- 提问列去掉 `<selection_quote>` 等标签，无 requestId 的用户消息也能正确归属
- `summary --days 30` 的按天输出不再被截断为 7 行

**1.1.0**
- 面板支持 7/30 天切换，快照可离线打开
- 模型同名不同 id 加后缀区分；移除上下文曲线中的缓存命中虚线

**1.0.0**
- 首版：summary / live / serve / watch / export

## 许可

[MIT](LICENSE) © DannyLam

统计全部在本机完成，脚本不发任何网络请求。
