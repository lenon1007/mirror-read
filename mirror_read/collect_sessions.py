#!/usr/bin/env python3
"""Collect past N days of user prompts across AI coding agents + optional read-only WeChat self-talks.

Supported local & remote sources:
1. Local AI sessions (read-only):
   - Claude Code (`~/.claude/projects/*/*.jsonl`)
   - Codex (`~/.codex/sessions/**/*.jsonl`)
   - OpenClaw (`~/.openclaw*/agents/*/agent/openclaw-agent.sqlite`)
   - T3 Code (`~/.t3/userdata/statev2.sqlite`)
2. Optional peer Macs / remote OpenClaw hosts over SSH, plus offline rolling JSON cache files
   (e.g. synced via iCloud / Synology Drive / Dropbox for laptops or desktops that sleep).
3. Optional WeChat self-speech via `wuuud` read-only endpoints (`/api/chat/accounts`,
   `/api/chat/sessions`, `/api/chat/messages`): extracts ONLY `isSent=True` messages, merges
   consecutive utterances within 180s with 1 preceding context message, filters news/wire blasts
   and shopping links, and strictly redacts API keys, tokens, passwords, verification codes, and phone numbers.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import glob
import json
import logging
import os
import re
import socket
import sqlite3
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

from mirror_read.config import load_config

logger = logging.getLogger("mirror_read.collect")

LOCAL_TZ = datetime.now().astimezone().tzinfo or timezone(timedelta(hours=8))
WUUUD_ALLOWED_PATHS = {"/api/chat/accounts", "/api/chat/sessions", "/api/chat/messages"}

WIRE_TEMPLATE_PAT = re.compile(
    r"(?:^|\s)(?:【(?:消息面上|温馨提醒|早报|晚报|快讯|研报精选|免责声明)|"
    r"\d{1,2}:\d{2}\s*【|群公告\s*[🏆📢]|"
    r"（财联社）|\(财联社\)|官方服务热线：|市场有风险，投资需谨慎)"
)
SHOP_NOISE_PAT = re.compile(
    r"(?:【淘宝】|e\.tb\.cn|我在京东发现了|大众点评|拼多多|点击链接直接打开)"
)

TRIVIAL_UTTERANCES = {
    "继续",
    "好的",
    "可以",
    "行",
    "ok",
    "OK",
    "好",
    "开始",
    "跑吧",
    "提交",
    "推送",
    "确认",
    "是的",
    "对",
    "没问题",
    "谢谢",
    "continue",
    "yes",
    "go ahead",
}


def redact_sensitive(text: str) -> str:
    """Redact API keys, tokens, passwords, verification codes, and phone numbers before writing to disk."""
    s = re.sub(r"\bsk-[A-Za-z0-9_-]{12,}\b", "<API_KEY>", text)
    s = re.sub(r"\bgh[pousr]_[A-Za-z0-9]{16,}\b", "<GITHUB_TOKEN>", s)
    s = re.sub(r"\bxox[baprs]-[0-9A-Za-z-]{12,}\b", "<SLACK_TOKEN>", s)
    s = re.sub(
        r"((?:密码|口令|password|passwd|secret|token|验证码)\s*[:：=]\s*)\S+",
        r"\1<REDACTED>",
        s,
        flags=re.I,
    )
    s = re.sub(r"user_code=[A-Za-z0-9-]+", "user_code=<REDACTED>", s)
    s = re.sub(r"\b1[3-9]\d{9}\b", "<PHONE>", s)
    return s


def _extract_t3_local(host_tag: str, cutoff_iso: str) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    t3_db = os.path.expanduser("~/.t3/userdata/statev2.sqlite")
    if not os.path.exists(t3_db):
        return results
    conn = sqlite3.connect(f"file:{t3_db}?mode=ro", uri=True)
    try:
        threads = dict(
            conn.execute("SELECT thread_id, title FROM orchestration_v2_projection_threads").fetchall()
        )
        rows = conn.execute(
            "SELECT thread_id, created_at, payload_json "
            "FROM orchestration_v2_projection_messages "
            "WHERE role='user' AND created_at >= ? ORDER BY created_at ASC",
            (cutoff_iso,),
        ).fetchall()
        for tid, cat, pjson in rows:
            payload = json.loads(pjson)
            if payload.get("createdBy") and payload.get("createdBy") != "user":
                continue
            txt = (payload.get("text") or "").strip()
            if len(txt) >= 6:
                results.append(
                    {
                        "host": host_tag,
                        "source": "t3",
                        "ts": cat,
                        "title": threads.get(tid, ""),
                        "text": redact_sensitive(txt[:800]),
                    }
                )
    except sqlite3.Error as exc:
        logger.debug("跳过 T3 SQLite 读取 (%s): %s", t3_db, exc)
    finally:
        conn.close()
    return results


def _extract_claude_local(
    host_tag: str,
    cutoff_iso: str,
    cutoff_ts: float,
    skip_single_headless: bool = False,
) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    for path in glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl")):
        if "subagents" in path or os.path.getmtime(path) < cutoff_ts:
            continue
        proj = os.path.basename(os.path.dirname(path))
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fp:
                lines = fp.readlines()
            user_msgs: list[tuple[str, str, str, str]] = []
            for line in lines:
                if '"type":"user"' not in line and '"type": "user"' not in line:
                    continue
                obj = json.loads(line)
                if obj.get("type") != "user" or obj.get("isSidechain") or obj.get("isMeta"):
                    continue
                ep = obj.get("entrypoint", "")
                ts = obj.get("timestamp") or ""
                if ts and ts < cutoff_iso:
                    continue
                msg = obj.get("message", {})
                content = msg.get("content", "") if isinstance(msg, dict) else str(msg)
                if isinstance(content, list):
                    txt = "\n".join(
                        c.get("text", "")
                        for c in content
                        if isinstance(c, dict) and c.get("type") == "text"
                    ).strip()
                else:
                    txt = str(content).strip()
                if not txt or len(txt) < 6:
                    continue
                if txt.startswith(("<command-name>", "<local-command", "[Request interrupted")):
                    continue
                if "## 任务背景（自动注入）" in txt:
                    continue
                user_msgs.append((ts, ep, obj.get("cwd", ""), txt))

            if skip_single_headless and len(user_msgs) == 1 and len(user_msgs[0][3]) > 1000:
                continue
            for ts, ep, cwd, txt in user_msgs:
                src_label = f"claude:{ep}:{proj[-25:]}" if ep else f"claude:{proj[-30:]}"
                results.append(
                    {
                        "host": host_tag,
                        "source": src_label,
                        "ts": ts,
                        "title": cwd,
                        "text": redact_sensitive(txt[:800]),
                    }
                )
        except Exception as exc:
            logger.warning("读取 %s Claude 会话日志失败 %s: %s", host_tag, path, exc)
    return results


def _extract_codex_local(host_tag: str, cutoff_ts: float) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    for path in glob.glob(os.path.expanduser("~/.codex/sessions/**/*.jsonl"), recursive=True):
        if os.path.getmtime(path) < cutoff_ts:
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fp:
                for line in fp:
                    obj = json.loads(line)
                    ts = obj.get("timestamp") or ""
                    payload = obj.get("payload", {})
                    if obj.get("type") == "event_msg" and payload.get("type") == "user_message":
                        txt = (payload.get("message") or "").strip()
                        if len(txt) >= 6:
                            results.append(
                                {
                                    "host": host_tag,
                                    "source": "codex",
                                    "ts": ts,
                                    "title": "",
                                    "text": redact_sensitive(txt[:800]),
                                }
                            )
        except Exception as exc:
            logger.warning("读取 %s Codex 会话日志失败 %s: %s", host_tag, path, exc)
    return results


def _extract_openclaw_local(host_tag: str, cutoff_ms: float) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    for db in sorted(glob.glob(os.path.expanduser("~/.openclaw*/agents/*/agent/openclaw-agent.sqlite"))):
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            sw_map = {
                sid: (skey or "", chan or "", sp or "")
                for sid, skey, chan, sp in conn.execute(
                    "SELECT session_id, session_key, channel, spawned_by FROM session_windows"
                ).fetchall()
            }
            rows = conn.execute(
                'SELECT c0, c1, c4 FROM session_transcript_fts_content WHERE c3="user" AND CAST(c4 AS REAL) >= ? ORDER BY CAST(c4 AS REAL) ASC',
                (cutoff_ms,),
            ).fetchall()
            for txt, sid, ts_ms in rows:
                txt = (txt or "").strip()
                if len(txt) < 4 or txt.startswith("[cron:") or "HEARTBEAT" in txt:
                    continue
                skey, chan, sp = sw_map.get(sid, ("", "", ""))
                if sp or ":subagent:" in skey or ":cron:" in skey or ":explicit:" in skey:
                    continue
                ts_iso = datetime.fromtimestamp(float(ts_ms) / 1000.0, tz=timezone.utc).isoformat()
                results.append(
                    {
                        "host": host_tag,
                        "source": f"openclaw:{chan or skey}",
                        "ts": ts_iso,
                        "title": skey,
                        "text": redact_sensitive(txt[:600]),
                    }
                )
        except sqlite3.Error as exc:
            logger.debug("跳过 OpenClaw SQLite 读取 (%s): %s", db, exc)
        finally:
            conn.close()
    return results


def collect_local_machine(host_tag: str, days: int) -> list[dict[str, str]]:
    cutoff_dt = datetime.now(timezone.utc) - timedelta(days=days)
    cutoff_iso = cutoff_dt.isoformat()
    cutoff_ts = cutoff_dt.timestamp()
    cutoff_ms = cutoff_ts * 1000
    items: list[dict[str, str]] = []
    items.extend(_extract_t3_local(host_tag, cutoff_iso))
    items.extend(_extract_claude_local(host_tag, cutoff_iso, cutoff_ts))
    items.extend(_extract_codex_local(host_tag, cutoff_ts))
    items.extend(_extract_openclaw_local(host_tag, cutoff_ms))
    logger.info("本机 (%s) 抽取完成: %d 条", host_tag, len(items))
    return items


def collect_peer_via_ssh(ssh_host: str, days: int, remote_cmd: str = "mirror-read") -> list[dict[str, str]]:
    res = subprocess.run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=5",
            ssh_host,
            remote_cmd,
            "collect",
            "--days",
            str(days),
            "--dump-self-json",
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    if res.returncode != 0:
        logger.info("对端主机 %s 当前离线或未安装 mirror-read (code=%d)，跳过实时抽取", ssh_host, res.returncode)
        return []
    try:
        items = json.loads(res.stdout)
        logger.info("经 SSH 从 %s 抽取完成: %d 条", ssh_host, len(items))
        return items
    except json.JSONDecodeError as exc:
        logger.warning("解析 %s 返回 JSON 失败: %s", ssh_host, exc)
        return []


def load_offline_cache_file(cache_path: str | Path, days: int) -> list[dict[str, str]]:
    p = Path(cache_path).expanduser()
    if not p.is_file():
        return []
    cutoff_iso = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    try:
        payload = json.loads(p.read_text(encoding="utf-8"))
        items = [
            it
            for it in payload.get("items", [])
            if not it.get("ts") or it["ts"] >= cutoff_iso[:16]
        ]
        logger.info("读取离线滚动缓存 %s (%s): 命中 %d 条", p.name, payload.get("exported_at", "?"), len(items))
        return items
    except Exception as exc:
        logger.warning("读取离线缓存失败 (%s): %s", p, exc)
        return []


def export_offline_cache(cache_path: str | Path, days: int = 21) -> None:
    p = Path(cache_path).expanduser()
    host_tag = socket.gethostname().split(".")[0] or "local"
    cleaned = clean_and_deduplicate(collect_local_machine(host_tag, days))
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.is_file():
        try:
            old = json.loads(p.read_text(encoding="utf-8"))
            if old.get("items") == cleaned:
                logger.info("离线会话缓存无新增变化（共 %d 条），跳过写入", len(cleaned))
                return
        except Exception:
            pass

    payload = {
        "exported_at": datetime.now(LOCAL_TZ).isoformat(timespec="seconds"),
        "host": host_tag,
        "window_days": days,
        "count": len(cleaned),
        "items": cleaned,
    }
    tmp_p = p.with_suffix(".json.tmp")
    tmp_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_p, p)
    logger.info("已更新离线滚动会话缓存: %s (%d 条)", p, len(cleaned))


def collect_remote_openclaw_via_ssh(ssh_host: str, days: int) -> list[dict[str, str]]:
    remote_code = f"""
import sqlite3, json, glob, os
from datetime import datetime, timedelta, timezone

cutoff_ms = (datetime.now(timezone.utc) - timedelta(days={days})).timestamp() * 1000
results = []
patterns = [os.path.expanduser("~/.openclaw*/agents/*/agent/openclaw-agent.sqlite")]
for pat in patterns:
    for db in sorted(glob.glob(pat)):
        parts = db.split("/")
        agent_name = parts[-3] if len(parts) >= 3 else "agent"
        conn = sqlite3.connect(f"file:{{db}}?mode=ro", uri=True)
        try:
            sw_map = {{
                sid: (skey or "", chan or "", sp or "")
                for sid, skey, chan, sp in conn.execute(
                    "SELECT session_id, session_key, channel, spawned_by FROM session_windows"
                ).fetchall()
            }}
            rows = conn.execute(
                'SELECT c0, c1, c4 FROM session_transcript_fts_content WHERE c3="user" AND CAST(c4 AS REAL) >= ? ORDER BY CAST(c4 AS REAL) ASC',
                (cutoff_ms,)
            ).fetchall()
            for txt, sid, ts_ms in rows:
                txt = (txt or "").strip()
                if not txt or len(txt) < 4:
                    continue
                skey, chan, sp = sw_map.get(sid, ("", "", ""))
                if sp or ":subagent:" in skey or ":cron:" in skey or ":explicit:" in skey:
                    continue
                if txt.startswith("[cron:") or "HEARTBEAT" in txt:
                    continue
                ts_iso = datetime.fromtimestamp(float(ts_ms) / 1000.0, tz=timezone.utc).isoformat()
                results.append({{
                    "host": "{ssh_host}",
                    "source": f"openclaw:{{agent_name}}:{{chan or skey}}",
                    "ts": ts_iso,
                    "title": skey,
                    "text": txt[:800],
                }})
        finally:
            conn.close()
for r in results:
    print(json.dumps(r, ensure_ascii=False))
"""
    res = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=12", ssh_host, "python3", "-"],
        input=remote_code,
        text=True,
        capture_output=True,
        check=False,
    )
    if res.returncode != 0:
        logger.warning("连接远端 OpenClaw 主机 %s 失败 (code=%d)", ssh_host, res.returncode)
        return []
    items = [json.loads(line) for line in res.stdout.splitlines() if line.strip()]
    for it in items:
        it["text"] = redact_sensitive(it.get("text", ""))
    logger.info("远端 OpenClaw (%s) 抽取完成: %d 条", ssh_host, len(items))
    return items


def merge_self_talk_messages(
    msgs: list[dict[str, Any]],
    chat_name: str,
    skip_domains: list[str] | None = None,
) -> list[dict[str, str]]:
    """Merge consecutive self-sent (`isSent=True`) messages within 180s and attach 1 preceding speaker context."""
    skip_doms = skip_domains or []

    def format_one_msg(m: dict[str, Any]) -> tuple[str, str]:
        rt = str(m.get("renderType") or "")
        c = str(m.get("content") or "").strip()
        t = str(m.get("title") or "").strip()
        if rt == "link":
            if SHOP_NOISE_PAT.search(f"{t} {c}"):
                return rt, ""
            txt = f"[分享文章] {t}"
        elif rt in ("file", "image", "video", "emoji"):
            return rt, ""
        elif rt == "voice":
            txt = str(m.get("voiceTranscript") or "").strip()
        else:
            txt = c or t
        return rt, redact_sensitive(re.sub(r"\s+", " ", txt).strip())

    if not any(m.get("isSent") for m in msgs):
        return []

    blocks: list[dict[str, str]] = []
    idx = 0
    while idx < len(msgs):
        m = msgs[idx]
        if not m.get("isSent"):
            idx += 1
            continue
        _, txt0 = format_one_msg(m)
        parts = [txt0] if txt0 else []
        quotes: list[str] = []
        q0 = redact_sensitive(re.sub(r"\s+", " ", str(m.get("quoteContent") or m.get("quoteTitle") or "").strip()))
        if q0:
            quotes.append(q0[:100])
        t_start = int(m.get("createTime") or 0)
        t_last = t_start
        nxt = idx + 1
        while (
            nxt < len(msgs)
            and msgs[nxt].get("isSent")
            and (int(msgs[nxt].get("createTime") or 0) - t_last) <= 180
        ):
            _, tn = format_one_msg(msgs[nxt])
            if tn:
                parts.append(tn)
            qn = redact_sensitive(
                re.sub(r"\s+", " ", str(msgs[nxt].get("quoteContent") or msgs[nxt].get("quoteTitle") or "").strip())
            )
            if qn and qn[:100] not in quotes:
                quotes.append(qn[:100])
            t_last = int(msgs[nxt].get("createTime") or 0)
            nxt += 1

        merged = "；".join(p for p in parts if p)
        ctx = ""
        for p_idx in range(idx - 1, max(-1, idx - 4), -1):
            pm = msgs[p_idx]
            if not pm.get("isSent") and (t_start - int(pm.get("createTime") or 0)) <= 1800:
                _, ptxt = format_one_msg(pm)
                if ptxt:
                    who = redact_sensitive(str(pm.get("senderDisplayName") or chat_name))
                    ctx = f"{who}: {ptxt[:110]}"
                    break

        idx = nxt
        if not merged or len(merged) < 12:
            continue
        if WIRE_TEMPLATE_PAT.search(merged) or SHOP_NOISE_PAT.search(merged):
            continue
        if re.match(r"^https?://\S+$", merged):
            continue
        if any(dom and dom in merged for dom in skip_doms):
            continue
        if "<REDACTED>" in merged and len(merged) < 45:
            continue

        at_s = datetime.fromtimestamp(t_start, LOCAL_TZ).strftime("%Y-%m-%d %H:%M")
        q_str = f" [引用: {quotes[0]}]" if quotes else ""
        ctx_str = f" (回应 {ctx})" if ctx else ""
        blocks.append({"at": at_s, "text": f"{merged[:380]}{q_str}{ctx_str}"})

    return blocks


def collect_wechat_wuuud(w_cfg: dict[str, Any], days: int) -> list[dict[str, Any]]:
    """Query read-only `wuuud` HTTP endpoints for past N days of self-sent WeChat reflections."""
    if not w_cfg.get("enabled"):
        return []
    base_url = str(w_cfg.get("base_url") or "").rstrip("/")
    token = ""
    token_env = str(w_cfg.get("token_env") or "").strip()
    if token_env:
        token = os.environ.get(token_env, "").strip()
    if not token and w_cfg.get("token_file"):
        tf = Path(str(w_cfg["token_file"])).expanduser()
        if tf.is_file():
            token = tf.read_text(encoding="utf-8").strip()
    if not base_url or not token:
        logger.warning("已启用 wechat_wuuud 但未配置 base_url 或 token，跳过微信语料抽取")
        return []

    skip_chat_re = re.compile(str(w_cfg.get("skip_chat_regex") or "(?:VIP|客服)"))
    skip_doms = [str(d) for d in (w_cfg.get("skip_message_domains") or [])]

    now = datetime.now(LOCAL_TZ)
    start_ts = int((now - timedelta(days=days)).timestamp())
    end_ts = int(now.timestamp())

    def make_session() -> requests.Session:
        sess = requests.Session()
        sess.trust_env = False
        sess.headers["Authorization"] = f"Bearer {token}"
        return sess

    def get_ro(sess: requests.Session, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if path not in WUUUD_ALLOWED_PATHS:
            raise RuntimeError(f"禁止调用非只读 wuuud 接口: {path}")
        resp = sess.get(base_url + path, params=params, timeout=60)
        resp.raise_for_status()
        data = resp.json()
        if data.get("status") == "error":
            raise RuntimeError(f"wuuud 返回错误: {data.get('message')}")
        return data

    try:
        s0 = make_session()
        accs = get_ro(s0, "/api/chat/accounts").get("switchableAccounts") or []
        if not accs:
            return []
        acc = accs[0]
        active_sessions: list[dict[str, Any]] = []
        off = 0
        while True:
            j = get_ro(
                s0,
                "/api/chat/sessions",
                {"account": acc, "limit": 500, "offset": off, "source": "auto", "preview": "none"},
            )
            batch = j.get("sessions") or []
            for x in batch:
                uname = str(x.get("username") or "")
                sname = str(x.get("name") or uname)
                if uname.startswith("gh_") or uname in ("weixin", "notifymessage", "newsapp") or "holder" in uname:
                    continue
                if skip_chat_re.search(sname):
                    continue
                if int(x.get("sortTimestamp") or 0) >= start_ts:
                    active_sessions.append(x)
            if not j.get("hasMore") or not batch:
                break
            unpinned_old = [x for x in batch if not x.get("isTop") and int(x.get("sortTimestamp") or 0) < start_ts]
            if len(unpinned_old) > 50:
                break
            off = j.get("nextOffset") or (off + 500)
    except Exception as exc:
        logger.warning("读取 wuuud 会话列表失败，降级跳过: %s", exc)
        return []

    def process_one(sess_info: dict[str, Any]) -> dict[str, Any] | None:
        hs = make_session()
        uname = str(sess_info["username"])
        sname = redact_sensitive(str(sess_info.get("name") or uname))
        msgs: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        moff = 0
        try:
            for _ in range(25):
                mj = get_ro(
                    hs,
                    "/api/chat/messages",
                    {
                        "account": acc,
                        "username": uname,
                        "start_time": start_ts,
                        "end_time": end_ts,
                        "limit": 500,
                        "offset": moff,
                        "order": "asc",
                        "source": "auto",
                    },
                )
                page = mj.get("messages") or []
                for m in page:
                    mid = str(m.get("id"))
                    if mid not in seen_ids:
                        seen_ids.add(mid)
                        msgs.append(m)
                if not mj.get("hasMore") or not page:
                    break
                moff += 500
        except Exception:
            return None
        blocks = merge_self_talk_messages(msgs, sname, skip_domains=skip_doms)
        if not blocks:
            return None
        return {
            "name": sname,
            "is_group": bool(sess_info.get("isGroup")),
            "count": len(blocks),
            "blocks": blocks,
        }

    chats: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for item in pool.map(process_one, active_sessions):
            if item:
                chats.append(item)
    chats.sort(key=lambda c: c["count"], reverse=True)
    return chats


def clean_and_deduplicate(raw_items: list[dict[str, str]]) -> list[dict[str, str]]:
    cleaned: list[dict[str, str]] = []
    for r in raw_items:
        src = r["source"]
        txt = r["text"].strip()
        if "sdk-cli" in src and "openclaw-workspace" in src:
            continue
        if "<user_request>" in txt.lower():
            m = re.search(r"<user_request>(.*?)</user_request>", txt, re.S | re.I)
            if m:
                txt = m.group(1).strip()
        if "untrusted metadata" in txt or "Conversation info (" in txt:
            parts = re.split(r"```\s*\n+", txt)
            if len(parts) > 1:
                txt = parts[-1].strip()
        txt = re.sub(r"^\[[A-Za-z]{3}\s+\d{4}-\d{2}-\d{2}[^\]]*\]\s*", "", txt).strip()
        if txt in TRIVIAL_UTTERANCES or len(txt) < 6:
            continue
        if txt.startswith(("[System", "System:")) or "Pre-compaction memory flush" in txt:
            continue
        if "Read HEARTBEAT.md" in txt or "cron:" in txt[:30]:
            continue
        cleaned.append(
            {
                "host": r["host"],
                "source": src,
                "ts": (r.get("ts") or "")[:16],
                "title": r.get("title", ""),
                "text": redact_sensitive(re.sub(r"\s+", " ", txt)[:380]),
            }
        )

    seen: set[str] = set()
    deduped: list[dict[str, str]] = []
    for it in sorted(cleaned, key=lambda x: x["ts"]):
        key = it["text"][:80]
        if key in seen:
            continue
        seen.add(key)
        deduped.append(it)
    return deduped


def collect_recent_workspace_files(roots: list[str], days: int) -> list[str]:
    cutoff_ts = (datetime.now(timezone.utc) - timedelta(days=days)).timestamp()
    matched: list[tuple[float, str]] = []
    for raw_root in roots:
        root = os.path.expanduser(raw_root)
        if not os.path.exists(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [
                d
                for d in dirnames
                if not d.startswith(".") and d not in ("node_modules", ".work", "raw", "缓存", "__pycache__", "venv")
            ]
            for fn in filenames:
                if not fn.endswith((".md", ".docx", ".pptx", ".pdf")):
                    continue
                full_p = os.path.join(dirpath, fn)
                try:
                    mtime = os.path.getmtime(full_p)
                except OSError:
                    continue
                if mtime >= cutoff_ts:
                    matched.append((mtime, full_p))

    matched.sort(key=lambda x: x[0], reverse=True)
    return [f"{datetime.fromtimestamp(mt).strftime('%Y-%m-%d %H:%M')}  {p}" for mt, p in matched[:250]]


def run_collection(
    cfg: dict[str, Any],
    out_dir: Path,
    days: int = 14,
    local_only: bool = False,
    skip_wechat: bool = False,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    host_tag = socket.gethostname().split(".")[0] or "local"
    raw: list[dict[str, str]] = []
    raw.extend(collect_local_machine(host_tag, days))

    rem_cfg = cfg.get("remote_sources") or {}
    if not local_only:
        for oc_host in rem_cfg.get("openclaw_ssh_hosts") or []:
            raw.extend(collect_remote_openclaw_via_ssh(str(oc_host), days))
        for cache_file in rem_cfg.get("offline_cache_files") or []:
            raw.extend(load_offline_cache_file(str(cache_file), days))
        for peer_host in rem_cfg.get("peer_ssh_hosts") or []:
            raw.extend(collect_peer_via_ssh(str(peer_host), days))

    deduped = clean_and_deduplicate(raw)
    ws_roots = [str(p) for p in (cfg.get("workspace_dirs") or [])]
    recent_files = collect_recent_workspace_files(ws_roots, days)
    wechat_chats = [] if (local_only or skip_wechat) else collect_wechat_wuuud(cfg.get("wechat_wuuud") or {}, days)

    (out_dir / "prompts.json").write_text(json.dumps(deduped, ensure_ascii=False, indent=2), encoding="utf-8")

    by_host: dict[str, list[dict[str, str]]] = {}
    for it in deduped:
        by_host.setdefault(it["host"], []).append(it)

    with open(out_dir / "cleaned_prompts.md", "w", encoding="utf-8") as fp:
        fp.write(f"# 近 {days} 天本人 AI Agent 提问汇总（去重后共 {len(deduped)} 条）\n\n")
        for h_name, items in sorted(by_host.items()):
            fp.write(f"## {h_name.upper()} ({len(items)} 条)\n\n")
            for it in items:
                title_part = (
                    f" [{it['title'][-35:]}]"
                    if it["title"] and not it["title"].startswith("agent:")
                    else ""
                )
                fp.write(f"- [{it['ts']}] ({it['source']}{title_part}): {it['text']}\n")
            fp.write("\n")

    wechat_total = sum(c["count"] for c in wechat_chats)
    with open(out_dir / "wechat_self_talks.md", "w", encoding="utf-8") as fp:
        fp.write(
            f"# 近 {days} 天微信本人发言与感悟切片（共 {len(wechat_chats)} 个会话，{wechat_total} 段连发合并发言）\n\n"
            "> 用途：补充 AI 会话之外的真实实操体感、决策两难，以及人生感悟、世界观碰撞与教育思考。\n\n"
        )
        for c in wechat_chats:
            kind_lbl = "群聊" if c["is_group"] else "私聊"
            fp.write(f"## [{kind_lbl}] {c['name']} ({c['count']} 段)\n\n")
            for b in c["blocks"]:
                fp.write(f"- [{b['at']}] {b['text']}\n")
            fp.write("\n")

    (out_dir / "recent_workspace_files.txt").write_text("\n".join(recent_files) + "\n", encoding="utf-8")
    return {
        "prompt_count": len(deduped),
        "wechat_chat_count": len(wechat_chats),
        "wechat_block_count": wechat_total,
        "workspace_file_count": len(recent_files),
        "out_dir": str(out_dir),
    }
