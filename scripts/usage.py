#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
wb-usage v1.4.0 —— WorkBuddy 本地会话用量统计引擎（只读）

作者：DannyLam· 与小窝（WorkBuddy AI 搭档）协作完成

数据来源（全部在本机，不联网）：
  1. ~/.workbuddy/projects/<项目编码>/<sessionId>.jsonl   逐步骤 token / 时间戳 / 工具调用
  2. ~/.workbuddy/workbuddy.db  (sessions / session_usage)  上下文占用、模型、标题、credit
  3. ~/.workbuddy/traces/<pid>/*.jsonl                     备用 span 数据（默认不读）

用法：
  usage.py summary [--days 7] [--session ID] [--json]
  usage.py live    [--session ID] [--json]
  usage.py serve   [--port 8787] [--session ID] [--open]
  usage.py export  [-o out.html] [--session ID]
"""

import argparse
import glob
import json
import os
import sqlite3
import sys
import time
from collections import Counter, OrderedDict, defaultdict

WB_HOME = os.path.expanduser(os.environ.get("WB_HOME", "~/.workbuddy"))
PROJECTS = os.path.join(WB_HOME, "projects")
DB_PATH = os.path.join(WB_HOME, "workbuddy.db")
CACHE_DIR = os.path.expanduser("~/.cache/wb-usage")
CACHE_FILE = os.path.join(CACHE_DIR, "sessions-cache.json")
CACHE_VERSION = 7
__version__ = "1.4.0"
AUTHOR = "DannyLam"

ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")


# ---------------------------------------------------------------- 基础工具

def ms_now():
    return int(time.time() * 1000)


def local_day(ts_ms):
    return time.strftime("%Y-%m-%d", time.localtime(ts_ms / 1000.0))


def fmt_tokens(n):
    n = int(n or 0)
    if n >= 1_000_000:
        return f"{n/1_000_000:.2f}M"
    if n >= 1000:
        return f"{n/1000:.1f}k"
    return str(n)


def fmt_dur(ms):
    ms = int(ms or 0)
    if ms <= 0:
        return "—"
    if ms < 1000:
        return f"{ms}ms"
    if ms < 60_000:
        return f"{ms/1000:.1f}s"
    m, s = divmod(int(ms / 1000), 60)
    if m < 60:
        return f"{m}m{s:02d}s"
    h, m = divmod(m, 60)
    return f"{h}h{m:02d}m"


def pct(v):
    try:
        return f"{float(v)*100:.0f}%"
    except Exception:
        return "—"


def percentile(values, p):
    if not values:
        return 0
    vs = sorted(values)
    k = (len(vs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(vs) - 1)
    return vs[lo] + (vs[hi] - vs[lo]) * (k - lo)


# ---------------------------------------------------------------- 数据库

def read_db():
    """读取 sessions / session_usage，失败则返回空表。"""
    out = {"sessions": {}, "usage": {}}
    if not os.path.exists(DB_PATH):
        return out
    try:
        con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2.0)
        con.row_factory = sqlite3.Row
        for row in con.execute(
            "SELECT id, cwd, title, custom_title, status, created_at, updated_at,"
            " model, context_window, mode, source_mode FROM sessions"
        ):
            d = dict(row)
            d["title"] = d.get("custom_title") or d.get("title")
            out["sessions"][d["id"]] = d
        for row in con.execute(
            "SELECT session_id, used, size, updated_at, credit_json FROM session_usage"
        ):
            d = dict(row)
            try:
                d["credit_map"] = json.loads(d.get("credit_json") or "{}")
            except Exception:
                d["credit_map"] = {}
            out["usage"][d["session_id"]] = d
        con.close()
    except Exception as e:  # 数据库被占用/结构变化时静默降级
        print(f"[wb-usage] DB 读取失败：{e}", file=sys.stderr)
    return out


# ---------------------------------------------------------------- 解析会话

def parse_file(path):
    """解析单个会话 jsonl，返回结构化摘要。"""
    sid = os.path.basename(path)[:-6]
    steps = []
    tools = []
    call_map = OrderedDict()
    user_turns = OrderedDict()
    cwd = None
    title = None
    n_user = 0
    cred_records = []
    first_ts = last_ts = None
    anchor = None
    pending_text = None
    model_seen = Counter()

    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            t = r.get("type")
            ts = r.get("timestamp")
            if ts:
                first_ts = ts if first_ts is None else min(first_ts, ts)
                last_ts = ts if last_ts is None else max(last_ts, ts)
            if cwd is None and r.get("cwd"):
                cwd = r.get("cwd")
            pd = r.get("providerData") or {}
            rid = pd.get("conversationRequestId")
            model = pd.get("requestModelId") or pd.get("model")
            model_name = pd.get("requestModelName") or model

            if t == "ai-title":
                title = r.get("aiTitle") or title

            if t == "message" and r.get("role") == "user":
                n_user += 1
                txt = _user_text(r)
                if rid:
                    if rid not in user_turns:
                        user_turns[rid] = {"ts": ts, "text": txt}
                elif txt:
                    # 有一类用户消息不带 conversationRequestId，先存着，
                    # 等下一次带 rid 的模型步骤出现时认领，否则提问列会空白。
                    pending_text = (ts, txt)
                anchor = ts or anchor
                continue

            if t == "credit-usage":
                try:
                    cred_records.append((rid, float(pd.get("credit") or 0), ts))
                except Exception:
                    pass
                continue

            ru = pd.get("rawUsage") or None
            if ru:
                st = {
                    "ts": ts,
                    "model": model or "unknown",
                    "model_name": model_name or model or "unknown",
                    "rid": rid,
                    "prompt": int(ru.get("prompt_tokens") or 0),
                    "completion": int(ru.get("completion_tokens") or 0),
                    "cached": int(ru.get("prompt_cache_hit_tokens") or
                                  (ru.get("prompt_tokens_details") or {}).get("cached_tokens") or
                                  ru.get("cached_tokens") or 0),
                    "thinking": int(ru.get("completion_thinking_tokens") or 0),
                    "credit": float(ru.get("credit") or 0),
                    "latency": (ts - anchor) if (ts and anchor and ts >= anchor) else 0,
                    "kind": t,
                }
                if rid and rid not in user_turns and pending_text:
                    user_turns[rid] = {"ts": pending_text[0], "text": pending_text[1]}
                    pending_text = None
                steps.append(st)
                model_seen[st["model"]] += 1
                anchor = ts or anchor

            if t == "function_call":
                call_map[r.get("callId")] = {
                    "name": r.get("name") or "?",
                    "ts": ts,
                    "rid": rid,
                    "done_ts": None,
                    "status": None,
                }
            elif t == "function_call_result":
                c = call_map.get(r.get("callId"))
                if c is not None:
                    c["done_ts"] = ts
                    c["status"] = r.get("status")
                anchor = ts or anchor

    for c in call_map.values():
        dur = (c["done_ts"] - c["ts"]) if (c["done_ts"] and c["ts"]) else 0
        tools.append({
            "name": c["name"],
            "ts": c["ts"],
            "ms": max(0, dur),
            "status": c["status"] or "unknown",
            "rid": c["rid"],
        })

    # 轮次（按 conversationRequestId 聚合）
    turns = OrderedDict()
    for st in steps:
        rid = st["rid"] or f"_nostep_{len(turns)}"
        t = turns.setdefault(rid, {
            "rid": rid, "start": st["ts"], "end": st["ts"], "steps": 0,
            "prompt_max": 0, "prompt_sum": 0, "completion": 0,
            "cached": 0, "credit": 0.0, "latency": 0, "tools": 0,
        })
        t["steps"] += 1
        t["prompt_max"] = max(t["prompt_max"], st["prompt"])
        t["prompt_sum"] += st["prompt"]
        t["completion"] += st["completion"]
        t["cached"] += st["cached"]
        t["credit"] += st["credit"]
        t["latency"] += st["latency"]
        if st["ts"]:
            t["start"] = min(t["start"] or st["ts"], st["ts"])
            t["end"] = max(t["end"] or st["ts"], st["ts"])

    for tl in tools:
        rid = tl["rid"]
        if rid in turns:
            turns[rid]["tools"] += 1
            if tl["ts"] and tl["ms"]:
                turns[rid]["end"] = max(turns[rid]["end"] or tl["ts"], tl["ts"] + tl["ms"])

    for rid, t in turns.items():
        u = user_turns.get(rid)
        t["user_ts"] = u["ts"] if u else None
        t["start"] = (u["ts"] if u and u["ts"] else t["start"])
        t["dur"] = max(0, (t["end"] - t["start"])) if (t["start"] and t["end"]) else 0
        if u:
            t["q"] = (u["text"] or "")[:120]
        else:
            t["q"] = ""
        t["tool_ms"] = sum(x["ms"] for x in tools if x["rid"] == rid)

    # 只有 tool 没有 token 的轮次（极少）也纳入
    for rid, u in user_turns.items():
        if rid not in turns:
            turns[rid] = {
                "rid": rid, "start": u["ts"], "end": u["ts"], "dur": 0,
                "steps": 0, "prompt_max": 0, "prompt_sum": 0, "completion": 0,
                "cached": 0, "credit": 0.0, "latency": 0, "tools": 0,
                "tool_ms": 0, "user_ts": u["ts"], "q": (u["text"] or "")[:120],
            }

    credit_from_steps = sum(s["credit"] for s in steps)
    credit_from_records = sum(c for _, c, _ in cred_records)

    return {
        "session_id": sid,
        "path": path,
        "cwd": cwd,
        "title": title,
        "first_ts": first_ts,
        "last_ts": last_ts,
        "n_user": n_user,
        "steps": steps,
        "turns": list(turns.values()),
        "tools": tools,
        "credit": credit_from_steps if credit_from_steps else credit_from_records,
        "credit_source": "rawUsage" if credit_from_steps else ("credit-usage" if credit_from_records else "none"),
        "models": dict(model_seen),
    }


def _user_text(rec):
    txt = []
    for c in rec.get("content") or []:
        if isinstance(c, dict):
            if c.get("type") in ("input_text", "text"):
                txt.append(c.get("text") or "")
        elif isinstance(c, str):
            txt.append(c)
    s = " ".join(txt)
    s = " ".join(s.split())
    import re as _re
    m = _re.search(r"<user_query>(.*?)</user_query>", s, _re.S)
    if m:
        s = m.group(1)
    # 去掉注入的 system-reminder，只留用户原话
    for marker in ("<system-reminder", "</system-reminder>"):
        while marker in s:
            i = s.find("<system-reminder")
            j = s.find("</system-reminder>")
            if i >= 0 and j > i:
                s = s[:i] + s[j + len("</system-reminder>"):]
            else:
                break
    # 选区引用（<selection_quote>）之类会以标签形式混进正文，去掉标签只留文字
    s = _re.sub(r"<[^>]+>", " ", s)
    return " ".join(s.split())[:400]


# ---------------------------------------------------------------- 缓存

def load_cache():
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        if d.get("version") == CACHE_VERSION:
            return d.get("files", {})
    except Exception:
        pass
    return {}


def save_cache(files):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        tmp = CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": CACHE_VERSION, "saved_at": ms_now(), "files": files}, f)
        os.replace(tmp, CACHE_FILE)
    except Exception as e:
        print(f"[wb-usage] 缓存写入失败：{e}", file=sys.stderr)


def _dedupe_paths(files):
    """同一个 session id 出现在多个项目目录时只保留一份。

    切换/移动工作区会让同一会话在两个 project 目录各留一份 jsonl，
    内容是新旧前缀关系；直接全读会把这段对话的 token 算两遍。
    保留 mtime 最新的那份（并列时取更大的），它通常是完整的。
    """
    best = {}
    for p in files:
        sid = os.path.basename(p)[:-6]
        try:
            st = os.stat(p)
        except OSError:
            continue
        cur = best.get(sid)
        if cur is None or (st.st_mtime, st.st_size) > (cur[1], cur[2]):
            best[sid] = (p, st.st_mtime, st.st_size)
    if len(best) == len(files):
        return files
    return sorted(v[0] for v in best.values())


def load_all_sessions(days=None, use_cache=True, progress=False):
    """扫描所有项目会话，返回 [session_dict]，带缓存。"""
    cache = load_cache() if use_cache else {}
    files = sorted(glob.glob(os.path.join(PROJECTS, "*", "*.jsonl")))
    files = _dedupe_paths(files)
    cutoff = ms_now() - days * 86400_000 if days else None
    out, new_cache, dirty = [], {}, False
    for i, path in enumerate(files):
        try:
            st = os.stat(path)
        except OSError:
            continue
        if cutoff and st.st_mtime * 1000 < cutoff:
            continue
        key = path
        c = cache.get(key)
        if c and c.get("mtime") == st.st_mtime and c.get("size") == st.st_size:
            s = c["data"]
        else:
            try:
                s = parse_file(path)
            except Exception as e:
                print(f"[wb-usage] 跳过 {path}: {e}", file=sys.stderr)
                continue
            dirty = True
        new_cache[key] = {"mtime": st.st_mtime, "size": st.st_size, "data": s}
        out.append(s)
        if progress and dirty and i % 8 == 0:
            print(f"  解析中 {i+1}/{len(files)} …", file=sys.stderr)
    if dirty:
        save_cache(new_cache)
    _apply_db_titles(out)
    return out


def _apply_db_titles(sessions):
    """用数据库里的标题覆盖 jsonl 里的 ai-title。

    jsonl 只在会话早期写一次 ai-title，用户之后重命名（custom_title）不会回写，
    所以必须以 DB 为准；DB 里 custom_title 优先于自动生成的 title。
    """
    meta = (read_db().get("sessions") or {})
    for s in sessions:
        m = meta.get(s["session_id"])
        if m and m.get("title"):
            s["title"] = m["title"]


# ---------------------------------------------------------------- 聚合

def session_totals(s):
    steps = s["steps"]
    prompt = sum(x["prompt"] for x in steps)
    completion = sum(x["completion"] for x in steps)
    cached = sum(x["cached"] for x in steps)
    thinking = sum(x["thinking"] for x in steps)
    tool_ms = sum(x["ms"] for x in s["tools"])
    turns = s["turns"]
    wall = (s["last_ts"] - s["first_ts"]) if (s["first_ts"] and s["last_ts"]) else 0
    durs = [t["dur"] for t in turns if t.get("dur")]
    return {
        "prompt": prompt,
        "completion": completion,
        "cached": cached,
        "thinking": thinking,
        "total": prompt + completion,
        "credit": s["credit"],
        "steps": len(steps),
        "turns": len(turns),
        "tools": len(s["tools"]),
        "tool_ms": tool_ms,
        "wall_ms": wall,
        "avg_turn_ms": (sum(durs) / len(durs)) if durs else 0,
        "p95_turn_ms": percentile(durs, 0.95),
        "max_turn_ms": max(durs) if durs else 0,
        "cache_rate": (cached / prompt) if prompt else 0,
        "ctx_peak": max([x["prompt"] for x in steps], default=0),
    }


def aggregate(sessions, days):
    today = ms_now()
    cutoff = today - days * 86400_000
    by_day = defaultdict(lambda: {"prompt": 0, "completion": 0, "cached": 0,
                                  "credit": 0.0, "steps": 0, "turns": 0, "tools": 0})
    by_model = defaultdict(lambda: {"prompt": 0, "completion": 0, "cached": 0,
                                    "credit": 0.0, "steps": 0})
    by_tool = defaultdict(lambda: {"count": 0, "ms": 0})
    by_project = defaultdict(lambda: {"prompt": 0, "completion": 0, "credit": 0.0,
                                      "turns": 0, "sessions": 0})
    sess_rows = []
    for s in sessions:
        in_range = s["last_ts"] and s["last_ts"] >= cutoff
        tot = session_totals(s)
        if in_range and tot["steps"]:
            sess_rows.append({
                "session_id": s["session_id"],
                "title": s["title"] or (s["cwd"] or "").split("/")[-1] or s["session_id"][:8],
                "cwd": s["cwd"],
                "last_ts": s["last_ts"],
                **{k: tot[k] for k in ("prompt", "completion", "cached", "credit",
                                       "steps", "turns", "tools", "wall_ms", "avg_turn_ms")},
            })
            p = by_project[s["cwd"] or "?"]
            p["sessions"] += 1
        for st in s["steps"]:
            if not st["ts"] or st["ts"] < cutoff:
                continue
            d = by_day[local_day(st["ts"])]
            d["prompt"] += st["prompt"]
            d["completion"] += st["completion"]
            d["cached"] += st["cached"]
            d["credit"] += st["credit"]
            d["steps"] += 1
            m = by_model[st["model"]]
            m["name"] = st.get("model_name") or st["model"]
            m["prompt"] += st["prompt"]
            m["completion"] += st["completion"]
            m["cached"] += st["cached"]
            m["credit"] += st["credit"]
            m["steps"] += 1
            if in_range:
                pr = by_project[s["cwd"] or "?"]
                pr["prompt"] += st["prompt"]
                pr["completion"] += st["completion"]
                pr["credit"] += st["credit"]
        if in_range:
            for t in s["turns"]:
                if not t["rid"]:
                    continue
                by_project[s["cwd"] or "?"]["turns"] += 1
                day_ts = t.get("start") or s["last_ts"]
                if day_ts and day_ts >= cutoff:
                    by_day[local_day(day_ts)]["turns"] += 1
            for tl in s["tools"]:
                if tl["ts"] and tl["ts"] >= cutoff:
                    by_tool[tl["name"]]["count"] += 1
                    by_tool[tl["name"]]["ms"] += tl["ms"]
                    by_day[local_day(tl["ts"])]["tools"] += 1

    import datetime as _dt
    start_day = _dt.date.today() - _dt.timedelta(days=days - 1)
    filled = []
    for i in range(days):
        d0 = start_day + _dt.timedelta(days=i)
        k = d0.isoformat()
        v = by_day.get(k) or {"prompt": 0, "completion": 0, "cached": 0,
                              "credit": 0.0, "steps": 0, "turns": 0, "tools": 0}
        filled.append({"date": k, **v})
    days_sorted = [(x["date"], x) for x in filled]
    return {
        "days": days,
        "by_day": [{"date": k, **v} for k, v in days_sorted],
        "by_model": _dedupe_model_names(sorted(
            ({"model": k, **v} for k, v in by_model.items()),
            key=lambda x: -(x["prompt"] + x["completion"]))),
        "by_tool": sorted(({"name": k, **v} for k, v in by_tool.items()),
                          key=lambda x: -x["count"])[:24],
        "by_project": sorted(({"cwd": k, **v} for k, v in by_project.items()),
                             key=lambda x: -(x["prompt"] + x["completion"]))[:12],
        "sessions": sorted(sess_rows, key=lambda x: -x["last_ts"])[:30],
        "totals": {
            "prompt": sum(v["prompt"] for v in by_day.values()),
            "completion": sum(v["completion"] for v in by_day.values()),
            "cached": sum(v["cached"] for v in by_day.values()),
            "credit": sum(v["credit"] for v in by_day.values()),
            "steps": sum(v["steps"] for v in by_day.values()),
            "turns": sum(v["turns"] for v in by_day.values()),
            "tools": sum(v["tools"] for v in by_day.values()),
        },
    }


def _dedupe_model_names(rows):
    """同名不同 id（如 hy4 / hy4std 都显示 Hy4）时补上 id，避免看起来重复。"""
    seen = Counter(r.get("name") or r["model"] for r in rows)
    for r in rows:
        nm = r.get("name") or r["model"]
        if seen[nm] > 1:
            r["name"] = f"{nm} · {r['model']}"
    return rows


# ---------------------------------------------------------------- 当前会话

def pick_session(sessions, want):
    if want:
        for s in sessions:
            if s["session_id"] == want or s["session_id"].startswith(want):
                return s
    live = [s for s in sessions if s["last_ts"]]
    if not live:
        return None
    return max(live, key=lambda s: s["last_ts"])


def live_payload(s, db, ctx_override=None, tail_turns=12, tail_steps=120):
    tot = session_totals(s)
    # 墙钟 = 首末记录时间差，会话隔天接着聊时这个数没有意义（能到几百小时）。
    # 真正代表"花了多少时间在干活"的是各轮时长之和，两个都给前端。
    tot["active_ms"] = sum((t.get("dur") or 0) for t in s["turns"])
    tot["span_ms"] = tot["wall_ms"]
    meta = db["sessions"].get(s["session_id"], {})
    usage = db["usage"].get(s["session_id"], {})
    size = int(usage.get("size") or meta.get("context_window") or ctx_override or 0)
    used = int(usage.get("used") or tot["ctx_peak"] or 0)
    steps = s["steps"]
    ctx_series = [{"ts": x["ts"], "p": x["prompt"], "c": x["cached"],
                   "m": x["model"], "rid": x["rid"]} for x in steps][-tail_steps:]
    # 上下文压缩点：prompt 大幅下降
    drops = []
    for a, b in zip(ctx_series, ctx_series[1:]):
        if a["p"] and b["p"] < a["p"] * 0.7 and a["p"] - b["p"] > 5000:
            drops.append(b["ts"])

    turns = sorted(s["turns"], key=lambda t: t.get("start") or 0)[-tail_turns:]
    now = ms_now()
    active = bool((usage.get("updated_at") or 0) > now - 120_000 or
                  (s["last_ts"] or 0) > now - 120_000)
    for i, t in enumerate(turns):
        if active and i == len(turns) - 1 and t.get("start"):
            t["dur"] = max(t.get("dur") or 0, now - t["start"])
            t["running"] = True
        t["llm_ms"] = t.get("latency") or 0
        t["overhead_ms"] = max(0, (t.get("dur") or 0) - t["llm_ms"] - (t.get("tool_ms") or 0))
        t["dur_fmt"] = fmt_dur(t.get("dur"))
        t["credit"] = round(t.get("credit") or 0, 3)

    tool_rank = defaultdict(lambda: {"count": 0, "ms": 0})
    for tl in s["tools"]:
        tool_rank[tl["name"]]["count"] += 1
        tool_rank[tl["name"]]["ms"] += tl["ms"]

    last_model = steps[-1].get("model_name") if steps else None
    return {
        "generated_at": ms_now(),
        "session": {
            "id": s["session_id"],
            "title": s["title"] or (s["cwd"] or "").split("/")[-1] or s["session_id"][:8],
            "cwd": s["cwd"],
            "model": last_model or (max(s["models"], key=s["models"].get) if s["models"] else meta.get("model") or "—"),
            "model_id": steps[-1].get("model") if steps else meta.get("model"),
            "status": meta.get("status") or "—",
            "first_ts": s["first_ts"],
            "last_ts": s["last_ts"],
            "ctx_used": used,
            "ctx_size": size,
            "ctx_pct": (used / size) if size else 0,
            "ctx_source": "db" if usage.get("used") else "last-step",
            "updated_at": max(usage.get("updated_at") or 0, s["last_ts"] or 0) or None,
        },
        "totals": tot,
        "ctx_series": ctx_series,
        "drops": drops,
        "turns": turns,
        "tools_rank": sorted(({"name": k, **v} for k, v in tool_rank.items()),
                             key=lambda x: -x["ms"])[:10],
        "models": s["models"],
    }


# ---------------------------------------------------------------- 文本报告

def cmd_summary(args):
    db = read_db()
    sessions = load_all_sessions(days=max(args.days, 30), progress=not args.json)
    agg = aggregate(sessions, args.days)
    live = pick_session(sessions, args.session)
    payload = live_payload(live, db, args.ctx_size) if live else None

    if args.json:
        print(json.dumps({"agg": agg, "live": payload}, ensure_ascii=False))
        return

    t = agg["totals"]
    L = []
    L.append(f"WorkBuddy 用量 · 近 {args.days} 天")
    L.append("─" * 52)
    L.append(f"会话 {len(agg['sessions'])}   轮次 {t['turns']}   模型步骤 {t['steps']}   工具调用 {t['tools']}")
    L.append(f"输入 token   {fmt_tokens(t['prompt'])}   （缓存命中 {fmt_tokens(t['cached'])}，"
             f"{pct(t['cached']/t['prompt'] if t['prompt'] else 0)}）")
    L.append(f"输出 token   {fmt_tokens(t['completion'])}")
    L.append(f"Credit       {t['credit']:.2f}")
    if payload:
        s = payload["session"]
        tot = payload["totals"]
        L.append("")
        L.append(f"当前会话  {s['title']}  [{s['model']}]")
        L.append(f"  上下文   {fmt_tokens(s['ctx_used'])} / {fmt_tokens(s['ctx_size'])}"
                 f"  ({pct(s['ctx_pct'])})" if s["ctx_size"] else
                 f"  上下文   {fmt_tokens(s['ctx_used'])}")
        L.append(f"  累计     {fmt_tokens(tot['prompt'] + tot['completion'])} token"
                 f" · {tot['credit']:.2f} credit · {tot['steps']} 步")
        L.append(f"  轮次     {tot['turns']} · 平均 {fmt_dur(tot['avg_turn_ms'])}"
                 f" · P95 {fmt_dur(tot['p95_turn_ms'])} · 最长 {fmt_dur(tot['max_turn_ms'])}")
    if agg["by_day"]:
        L.append("")
        L.append("按天（token 输入 / 输出 / credit）")
        run = 0
        for d in agg["by_day"]:
            if not (d["prompt"] or d["completion"] or d["credit"]):
                run += 1
                continue
            if run:
                L.append(f"  （{run} 天无记录）")
                run = 0
            L.append(f"  {d['date']}  {fmt_tokens(d['prompt']):>8}  {fmt_tokens(d['completion']):>6}"
                     f"  {d['credit']:>7.2f}")
        if run:
            L.append(f"  （{run} 天无记录）")
    if agg["by_model"]:
        L.append("")
        L.append("按模型")
        for m in agg["by_model"][:6]:
            L.append(f"  {(m.get('name') or m['model']):<24} {fmt_tokens(m['prompt'] + m['completion']):>8}"
                     f"  {m['steps']:>5} 步  {m['credit']:>7.2f} credit")
    if agg["by_tool"]:
        L.append("")
        L.append("工具 Top（次数 / 累计耗时）")
        for x in agg["by_tool"][:8]:
            L.append(f"  {x['name']:<20} {x['count']:>5} 次  {fmt_dur(x['ms']):>8}")
    print("\n".join(L))


def cmd_live(args):
    db = read_db()
    sessions = load_all_sessions(days=3)
    s = pick_session(sessions, args.session)
    if not s:
        print("没有找到会话数据", file=sys.stderr)
        return 1
    p = live_payload(s, db, args.ctx_size)
    if args.json:
        print(json.dumps(p, ensure_ascii=False))
        return 0
    S = p["session"]
    print(f"{S['title']}  [{S['model']}]  {S['status']}")
    print(f"上下文 {fmt_tokens(S['ctx_used'])} / {fmt_tokens(S['ctx_size'])} ({pct(S['ctx_pct'])})")
    print(f"步骤 {p['totals']['steps']} · 轮次 {p['totals']['turns']} · "
          f"累计 {fmt_tokens(p['totals']['prompt'] + p['totals']['completion'])} token · "
          f"{p['totals']['credit']:.2f} credit")
    return 0


# ---------------------------------------------------------------- HTTP 服务

def make_handler(default_session):
    class Handler(__import__("http.server").server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            from urllib.parse import urlparse, parse_qs
            u = urlparse(self.path)
            q = parse_qs(u.query)
            try:
                if u.path in ("/", "/index.html"):
                    path = os.path.join(ASSETS, "dashboard.html")
                    with open(path, "rb") as f:
                        self._send(200, f.read(), "text/html; charset=utf-8")
                    return
                if u.path == "/api/live":
                    db = read_db()
                    # 用 30 天而不是 3 天：下拉框要能切到"近期会话"里列出的那些，
                    # 只读 3 天会导致选项只有一两个、且选老的会回落到默认会话。
                    sessions = load_all_sessions(days=30)
                    want = (q.get("session") or [default_session])[0]
                    s = pick_session(sessions, want) or (
                        max(sessions, key=lambda x: x["last_ts"] or 0) if sessions else None)
                    if not s:
                        self._send(200, json.dumps({"error": "no session"}, ensure_ascii=False))
                        return
                    payload = live_payload(s, db)
                    payload["recent"] = sorted(
                        ({"id": x["session_id"],
                          "title": x["title"] or (x["cwd"] or "").split("/")[-1],
                          "cwd": x["cwd"], "last_ts": x["last_ts"]}
                         for x in sessions if x["last_ts"]),
                        key=lambda x: -x["last_ts"])[:12]
                    self._send(200, json.dumps(payload, ensure_ascii=False))
                    return
                if u.path == "/api/history":
                    days = int((q.get("days") or ["30"])[0])
                    days = max(7, min(90, days))
                    sessions = load_all_sessions(days=max(days, 30))
                    self._send(200, json.dumps(aggregate(sessions, days), ensure_ascii=False))
                    return
                self._send(404, json.dumps({"error": "not found"}))
            except Exception as e:
                import traceback
                traceback.print_exc()
                self._send(500, json.dumps({"error": str(e)}, ensure_ascii=False))

    return Handler


def cmd_serve(args):
    from http.server import ThreadingHTTPServer
    handler = make_handler(args.session)
    httpd = ThreadingHTTPServer(("127.0.0.1", args.port), handler)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"wb-usage 面板：{url}")
    if args.open:
        try:
            import webbrowser
            webbrowser.open(url)
        except Exception:
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


def cmd_watch(args):
    """终端单行实时状态（无状态栏时的替代品）。"""
    db = read_db()
    sessions = load_all_sessions(days=3)
    s = pick_session(sessions, args.session)
    if not s:
        print("没有找到会话数据", file=sys.stderr)
        return 1
    sid = s["session_id"]
    try:
        while True:
            db = read_db()
            fresh = load_all_sessions(days=3)
            s2 = pick_session(fresh, sid) or s
            p = live_payload(s2, db, args.ctx_size)
            S = p["session"]
            T = p["totals"]
            bar_n = 12
            filled = int(round(min(1.0, S["ctx_pct"]) * bar_n))
            bar = "█" * filled + "·" * (bar_n - filled)
            line = (f"ctx {pct(S['ctx_pct']):>4} [{bar}] "
                    f"{fmt_tokens(S['ctx_used'])}/{fmt_tokens(S['ctx_size']) or '?'}  "
                    f"turns {T['turns']:<3} steps {T['steps']:<3} "
                    f"tok {fmt_tokens(T['prompt']+T['completion']):>6}  "
                    f"credit {T['credit']:.2f}  {S['model']}")
            print("\r\033[K" + line, end="", flush=True)
            time.sleep(max(1, args.interval))
    except KeyboardInterrupt:
        print()
        return 0


def _redact_export(payload, hist, bundle):
    """隐去本地路径、会话标题与提问原文，用于对外分享或截图。

    只替换"能定位到你"的部分，所有数值、模型名、工具名原样保留——
    这些才是有信息量的内容。
    """
    import hashlib

    order = {}

    def reg(sid):
        if sid and sid not in order:
            order[sid] = len(order) + 1
        return order.get(sid) or 0

    def mask_path(p):
        if not p:
            return p
        return "~/…/" + hashlib.sha1(p.encode("utf-8")).hexdigest()[:6]

    def fix_session(d):
        if not isinstance(d, dict):
            return
        sid = d.get("id") or d.get("session_id")
        n = reg(sid)
        if "title" in d:
            d["title"] = f"会话 {n}" if n else "会话"
        if "cwd" in d:
            d["cwd"] = mask_path(d["cwd"])

    def fix_payload(p):
        if not p:
            return
        fix_session(p.get("session") or {})
        for t in p.get("turns") or []:
            if t.get("q"):
                t["q"] = "（提问内容已隐去）"
        for r in p.get("recent") or []:
            fix_session(r)

    fix_payload(payload)
    for p in (bundle or {}).values():
        fix_payload(p)
    for r in (hist or {}).get("sessions") or []:
        fix_session(r)
    for r in (hist or {}).get("by_project") or []:
        if "cwd" in r:
            r["cwd"] = mask_path(r["cwd"])
    return payload, hist, bundle


def cmd_export(args):
    db = read_db()
    sessions = load_all_sessions(days=max(args.days, 30))
    s = pick_session(sessions, args.session)
    payload = live_payload(s, db) if s else {}
    hist = aggregate(sessions, 30)
    # 快照里没有后端，切会话只能在本地做；把近期会话的完整 payload 一起塞进去，
    # 否则下拉框能点但点了没反应（file:// 下 fetch 必失败）。
    bundle = {}
    ranked = sorted(sessions, key=lambda x: -(x["last_ts"] or 0))
    keep = [x for x in ranked if x["session_id"] != (s or {}).get("session_id")]
    keep = keep[:args.bundle]
    if s:
        keep = [s] + keep
    for x in keep:
        p = live_payload(x, db)
        p.pop("recent", None)      # 每份都带一份列表会重复十几次
        bundle[x["session_id"]] = p
    if args.redact:
        _redact_export(payload, hist, bundle)
    with open(os.path.join(ASSETS, "dashboard.html"), "r", encoding="utf-8") as f:
        html = f.read()
    blob = json.dumps({"snapshot": payload, "history": hist, "sessions": bundle},
                      ensure_ascii=False).replace("</", "<\\/")
    html = html.replace("/*SNAPSHOT_PLACEHOLDER*/",
                        "window.__WB_SNAPSHOT_DATA__=" + blob + ";")
    out = args.out or os.path.expanduser("~/Desktop/wb-usage.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"已导出快照：{out}（内置 {len(bundle)} 个会话，{os.path.getsize(out)//1024} KB）")


def main():
    ap = argparse.ArgumentParser(description=f"WorkBuddy 会话用量统计 v{__version__}  by {AUTHOR}")
    ap.add_argument("--version", action="version",
                    version=f"wb-usage {__version__}  by {AUTHOR}")
    ap.add_argument("--ctx-size", type=int, default=None, help="覆盖上下文窗口上限")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("summary", help="文本汇总")
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--session", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_summary)

    p = sub.add_parser("live", help="当前会话快照")
    p.add_argument("--session", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_live)

    p = sub.add_parser("serve", help="启动本地面板")
    p.add_argument("--port", type=int, default=8787)
    p.add_argument("--session", default=None)
    p.add_argument("--open", action="store_true")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("watch", help="终端单行实时状态")
    p.add_argument("--session", default=None)
    p.add_argument("--interval", type=float, default=3.0)
    p.set_defaults(func=cmd_watch)

    p = sub.add_parser("export", help="导出单文件 HTML 快照")
    p.add_argument("-o", "--out", default=None)
    p.add_argument("--session", default=None)
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--bundle", type=int, default=10,
                   help="快照内置多少个可切换会话（0 表示只带当前会话）")
    p.add_argument("--redact", action="store_true",
                   help="隐去本地路径、会话标题与提问原文，便于对外分享或截图")
    p.set_defaults(func=cmd_export)

    args = ap.parse_args()
    sys.exit(args.func(args) or 0)


if __name__ == "__main__":
    main()
