# wb-usage

**Usage dashboard for WorkBuddy: tokens, context usage, latency breakdown, credits.**

[中文](README.md) · [Changelog](#changelog) · [MIT License](LICENSE)

Reads the session files WorkBuddy writes to disk and works out what you actually spent. No network calls, no uploads, no modification of any session data.

Three forms: a CLI report, a self-contained HTML snapshot, and a persistent panel in WorkBuddy's left sidebar (see [Sidebar panel](#sidebar-panel-optional)).

> **Unofficial.** This tool parses WorkBuddy's internal file formats (`projects/*/*.jsonl` and `workbuddy.db`). Those formats are undocumented and may change between app releases. Not affiliated with Tencent; don't use it as a source of official pricing.

![Dashboard preview](docs/preview.png)

## What it answers

| Question | Where to look |
|---|---|
| How much context is left in this session? Will it compact? | "Context" gauge at the top — the app's own number, not an estimate |
| How many tokens and credits over the last week / month? | Trend chart, switchable between 7 and 30 days |
| Why was that turn so slow — the model or the tools? | Per-turn breakdown: blue = model, orange = tools, grey = other |
| Which model burns the most money? | "By model" table, including cost per million tokens |
| Which session was the most expensive? | "Recent sessions" list, click to switch |
| When did context get compacted? | Red markers on the context growth curve |

## Install

As a WorkBuddy skill (recommended — then just ask "how much have I used?" in chat):

```bash
git clone https://github.com/malynnad/wb-usage.git
cd wb-usage && bash install.sh
```

Mainland China mirrors: `https://gitee.com/dannylam/wb-usage` or `https://gitcode.com/DannyLam/wb-usage`. All three stay in sync.

`install.sh` copies the skill to `~/.workbuddy/skills/wb-usage/` and runs a self-check. You can also copy the repo there manually and restart WorkBuddy.

Just want to run it once?

```bash
python3 scripts/usage.py summary --days 7
```

Requirements: python3 (ships with macOS and most Linux distros). No third-party dependencies, no `pip install`.

### Sidebar panel (optional)

Installs a persistent entry in WorkBuddy's left sidebar — no browser tab, no `serve` process:

```bash
bash extension/install.sh                            # installs into /Applications/WorkBuddy.app
bash extension/install.sh /path/to/WorkBuddy.app 8   # custom app path and bundled session count (default 8)
```

It copies `extension/` into the app's `resources/extensions/wb-usage/` and registers it with a `bundled` source (`kind: "builtin"` in `distribution.json`), which **skips signature verification**. The panel itself is a static iframe page: zero processes, zero ports.

Trade-offs worth knowing:

- **The panel is a snapshot, not live data.** Numbers are frozen at the moment of `export`. Re-run `export` to overwrite `extension/ui/index.html`, then run `install.sh` again. For live numbers, use `serve`.
- **App updates overwrite `resources/extensions/`**, so the extension disappears; re-run `install.sh`.
- Writing into the app bundle breaks its code-signing seal (`codesign --verify` reports `a sealed resource is missing or invalid`). Installed apps normally keep launching, but this is not risk-free — skip it if that bothers you.
- Uninstall: `rm -rf "/Applications/WorkBuddy.app/Contents/Resources/app.asar.unpacked/resources/extensions/wb-usage"`

`extension/ui/index.html` is a generated artifact containing real session titles and prompts, so `.gitignore` excludes it; when missing, `install.sh` generates it from local data instead of shipping someone else's sessions.

## Usage

```bash
S=~/.workbuddy/skills/wb-usage/scripts/usage.py

python3 $S summary --days 7            # text report
python3 $S live                        # snapshot of the current session
python3 $S serve --port 8787 --open    # live dashboard, refreshes every 2s
python3 $S watch                       # single-line status in the terminal
python3 $S export -o usage.html        # self-contained HTML snapshot
```

Options:

| Flag | Purpose |
|---|---|
| `--days N` | Window for `summary`, default 7 |
| `--session <id prefix>` | Target session; defaults to the most recent one |
| `--json` | Raw JSON output for further processing |
| `--ctx-size N` | Override the context window size (when the DB is unreadable) |
| `--bundle N` | How many switchable sessions a snapshot embeds, default 10; `0` = current only |
| `--redact` | Strip local paths, session titles and prompt text from an export |

`serve` is a long-running process — start it in the background yourself (e.g. `nohup ... &`). The HTML from `export` is fully self-contained: double-click to open, send it to anyone. The 7/30-day toggle and session switching both happen locally, no backend needed.

## Redact before you share

An exported snapshot **does** contain session titles, workspace paths and prompt text by default. For screenshots or sending to other people, add `--redact`:

```bash
python3 $S export -o demo.html --redact
```

Paths become `~/…/<hash>`, titles become "Session 1", "Session 2", prompts become a placeholder. All numbers, model names and tool names stay intact.

## How the numbers are calculated

A few of these are easy to misread:

- **Total tokens are billing tokens.** Every model call resends the full context, so "200M tokens" does not mean the context held 200M — the actual context is tens to hundreds of k. The dashboard shows both separately.
- **Context usage** comes from `session_usage.used/size` in `workbuddy.db` — the app's own figure. Falls back to the last step's prompt tokens when unavailable.
- **Cache hit rate** = `prompt_cache_hit_tokens / prompt_tokens`. 95%+ is normal; a sudden drop usually means that step missed the cache, which makes credits noticeably more expensive.
- **Latency** is the sum of per-turn durations, not first-to-last timestamp. A session resumed the next day would otherwise report hundreds of hours. Turn duration = user message → last record of that turn; model time = previous tool result/user message → this model call; tool time = `function_call` → `function_call_result`; the rest is "other".

## Data sources

| Source | Contents |
|---|---|
| `~/.workbuddy/projects/<project>/<sessionId>.jsonl` | Per-step `providerData.rawUsage` (prompt / completion / cache hits / thinking / credit), millisecond timestamps, tool calls and results |
| `~/.workbuddy/workbuddy.db` | `sessions` (title, model, context window), `session_usage` (live usage, credit) |

Aggregated results are cached in `~/.cache/wb-usage/sessions-cache.json`, invalidated by file mtime+size. Delete it to force a full rebuild (~1.5s cold, ~50ms warm).

### Two parsing gotchas worth knowing

1. **Titles come from the database.** The `ai-title` record in the JSONL is written once early in a session; renaming writes `sessions.custom_title`, which never goes back to the log. Priority: `custom_title` > `title` > `ai-title`.
2. **One session id can live in two project directories.** Switching or moving a workspace leaves an old and a new copy of the same JSONL (the contents are old/new prefixes of each other). Only the newest by mtime is counted, otherwise the conversation is billed twice — measured at 7.9% inflation.

Both of these are scars, not hypotheticals.

## Limitations

- Only files still on disk are counted; deleted sessions disappear from the totals
- Subagent tokens are folded into the parent session, not listed separately
- The sidebar panel gives you a persistent entry point, but it is a **static snapshot** and does not refresh itself; use `serve` or `watch` for live numbers
- "By model" and "Recent sessions" are fixed to a 30-day window; only the trend chart toggles 7/30
- Snapshots embed the 10 most recent sessions by default (8 when installed via the extension); older ones show "not included in this snapshot"
- **Verified only on macOS 14 + WorkBuddy 2.176.0.** Linux should behave identically (pure stdlib + stdlib sqlite3) but is untested on real hardware. Windows untested.

## Changelog

**1.4.0**
- Added the sidebar panel: a persistent "Usage" entry in WorkBuddy's left sidebar, loading an exported snapshot in a static iframe
- Session switching in the panel moved to always-visible chips in the document flow; the old header dropdown is gone because the host window's drag region covers the top of an extension iframe and swallows clicks on popovers and native `<select>` alike
- `extension/install.sh` accepts an app path and session count, and generates the snapshot from local data when it is missing

**1.3.0**
- Renamed from `workbuddy-usage` to `wb-usage`; cache directory is now `~/.cache/wb-usage/`
- Added `export --redact` to strip local paths, session titles and prompt text
- Added English README and MIT License

**1.2.1**
- Corrected the author credit (no functional change)

**1.2.0**
- Snapshots embed the 10 most recent sessions, so switching works offline (the dropdown previously did nothing)
- Session titles now come from `custom_title` in the DB, so renames take effect immediately
- Fixed double counting when one session spans two project directories (~7.9% inflation over 30 days)
- Latency KPI now sums per-turn durations, with a separate "spans N days" note (it used to report meaningless values like 553 hours)
- Prompt column strips `<selection_quote>` tags; user messages without a requestId are now attributed correctly
- `summary --days 30` no longer truncates its daily output to 7 rows

**1.1.0**
- 7/30-day toggle on the dashboard; snapshots open offline
- Distinguish models that share a display name; removed the cache-hit dashed line from the context curve

**1.0.0**
- First release: summary / live / serve / watch / export

## License

[MIT](LICENSE) © DannyLam

All analysis happens locally. The scripts make no network requests.
