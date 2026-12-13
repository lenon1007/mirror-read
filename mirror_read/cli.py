#!/usr/bin/env python3
"""Unified CLI & automated biweekly orchestrator for `mirror-read`."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from mirror_read.build_omnibus_epub import (
    build_ledger_epub,
    build_omnibus,
    extract_epub_spine_and_text,
)
from mirror_read.collect_sessions import export_offline_cache, run_collection
from mirror_read.config import DEFAULT_CONFIG_PATH, ensure_data_layout, load_config
from mirror_read.deliver_weread import deliver_books, login_weread_browser
from mirror_read.weread_catalog import search_weread_live_book

logger = logging.getLogger("mirror_read.cli")


def check_due(state_yaml: Path, today: date, cadence_days: int = 14) -> tuple[bool, str]:
    """Return whether today reaches the biweekly rotation date (`next_due_at` or `>= cadence_days - 1`)."""
    if not state_yaml.is_file():
        return True, "未找到书架状态文件，首次运行"
    data = yaml.safe_load(state_yaml.read_text(encoding="utf-8")) or {}
    sc = data.get("schedule_config") or {}
    next_due_s = str(sc.get("next_due_at") or "").strip()
    if next_due_s:
        due_dt = date.fromisoformat(next_due_s[:10])
        if today >= due_dt:
            return True, f"已到达预定换书日 {due_dt.isoformat()}"
        return False, f"未到下次换书日 {due_dt.isoformat()}（今日 {today.isoformat()}），跳过"

    last_s = str(sc.get("last_run_at") or data.get("updated_at") or "").strip()
    if not last_s:
        return True, "无历史运行记录，首次运行"
    last_dt = date.fromisoformat(last_s[:10])
    elapsed = (today - last_dt).days
    if elapsed >= max(1, cadence_days - 1):
        return True, f"距上次换书 ({last_dt.isoformat()}) 已满 {elapsed} 天"
    return False, f"距上次换书 ({last_dt.isoformat()}) 仅 {elapsed} 天，跳过"


def validate_main_books_plan(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Validate `2 + 0/1` Main-Track plan (2 baseline slots + optional Slot 3 Life & Philosophy seat)."""
    books = list(plan.get("main_books") or [])
    if len(books) < 2:
        raise ValueError(f"主轨选书不足 2 本（实际 {len(books)} 本）")
    if len(books) > 3:
        books = books[:3]
    return books


def invoke_headless_agent(llm_cfg: dict[str, Any], prompt: str, cwd: Path, timeout_s: int = 1800) -> str:
    """Invoke a local coding agent CLI (`claude`, `codex`, `agy`, `kimi`, or custom template) with write access."""
    engine = str(llm_cfg.get("engine") or "claude").strip().lower()
    model = str(llm_cfg.get("model") or "").strip()
    effort = str(llm_cfg.get("effort") or "").strip()
    custom_tpl = str(llm_cfg.get("cmd_template") or "").strip()

    prompt_file = cwd / f"_prompt_{int(datetime.now().timestamp())}.txt"
    prompt_file.write_text(prompt, encoding="utf-8")

    if custom_tpl:
        formatted = custom_tpl.format(prompt_file=shlex.quote(str(prompt_file)), model=shlex.quote(model))
        res = subprocess.run(["/bin/sh", "-c", formatted], cwd=str(cwd), capture_output=True, text=True, timeout=timeout_s, check=False)
    elif engine == "claude":
        cmd = ["claude", "-p", "--dangerously-skip-permissions"]
        if model:
            cmd.extend(["--model", model])
        if effort:
            cmd.extend(["--effort", effort])
        cmd.append(prompt)
        res = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout_s, check=False)
    elif engine == "codex":
        cmd = ["codex", "exec", "--dangerously-bypass-approvals-and-sandbox", "--skip-git-repo-check"]
        if model:
            cmd.extend(["-m", model])
        cmd.append(prompt)
        res = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout_s, check=False)
    elif engine == "agy":
        cmd = ["agy", "-p", prompt]
        if model:
            cmd.extend(["--model", model])
        res = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout_s, check=False)
    elif engine == "kimi":
        cmd = ["kimi", "--quiet", "-y", "-p", prompt]
        if model:
            cmd.extend(["-m", model])
        res = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout_s, check=False)
    else:
        raise ValueError(f"不支持的 engine: {engine}（支持 claude / codex / agy / kimi 或自定义 cmd_template）")

    if res.returncode != 0:
        raise RuntimeError(f"调用 {engine} 失败 (code={res.returncode}): {(res.stderr or res.stdout)[-400:]}")
    return (res.stdout or "").strip()


def resolve_or_download_epub(query: str, dest_epub: Path, download_cmd_template: str) -> Path:
    """Resolve an existing original EPUB in `书库/`, or run user's optional `download_cmd_template`."""
    if dest_epub.is_file():
        return dest_epub
    if not download_cmd_template.strip():
        raise FileNotFoundError(
            f"书库中未找到原书 `{dest_epub}`，且未配置 `book_source.download_cmd_template`。"
            f"请先将该书 EPUB 放入 `{dest_epub}`，或在 config.yaml 中配置自动下载钩子。"
        )
    dest_epub.parent.mkdir(parents=True, exist_ok=True)
    cmd = download_cmd_template.format(
        query=shlex.quote(query),
        output=shlex.quote(str(dest_epub)),
    )
    res = subprocess.run(["/bin/sh", "-c", cmd], capture_output=True, text=True, timeout=300, check=False)
    if res.returncode != 0 or not dest_epub.is_file():
        raise RuntimeError(f"下载钩子执行失败 ({query}): {(res.stderr or res.stdout)[-300:]}")
    return dest_epub


def rotate_weread_shelf(weread_cfg: dict[str, Any], keywords: list[str], out_json: Path) -> tuple[bool, str]:
    """Invoke headless macOS `WeReadRotator.app` (`open -W -g -a`) for zero-focus-theft folder rotation."""
    if sys.platform != "darwin":
        return False, "当前非 macOS 系统，跳过 WeRead.app 本机自动归组"
    rotator_app = Path(str(weread_cfg.get("rotator_app") or "~/Applications/WeReadRotator.app")).expanduser()
    active_folder = str(weread_cfg.get("active_folder") or "本周荐书")
    archive_folder = str(weread_cfg.get("archive_folder") or "历史荐书")
    if not rotator_app.is_dir():
        return False, f"未安装 {rotator_app}（可运行 `bash macos/build_rotator_app.sh` 编译）"

    subprocess.run(
        [
            "/usr/bin/open",
            "-W",
            "-g",
            "-a",
            str(rotator_app),
            "--args",
            "--out",
            str(out_json),
            "--active-group",
            active_folder,
            "--archive-group",
            archive_folder,
            "rotate",
            *keywords,
        ],
        timeout=180,
        check=False,
    )
    if not out_json.is_file():
        return False, "WeReadRotator.app 未产出回执文件"
    r_obj = json.loads(out_json.read_text(encoding="utf-8"))
    ok = bool(r_obj.get("ok"))
    errs = "；".join(r_obj.get("errors") or [])
    return ok, ("" if ok else (errs or "分组轮换未完成"))


def send_notification(notify_cfg: dict[str, Any], message: str) -> None:
    env_key = str(notify_cfg.get("webhook_url_env") or "").strip()
    if env_key:
        wh_url = os.environ.get(env_key, "").strip()
        if wh_url:
            payload = json.dumps({"msg_type": "text", "content": {"text": message}, "text": message}, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(wh_url, data=payload, headers={"Content-Type": "application/json; charset=utf-8"}, method="POST")
            try:
                urllib.request.urlopen(req, timeout=15).read()
            except Exception as exc:
                logger.warning("Webhook 通知发送失败: %s", exc)
    cmd_tpl = str(notify_cfg.get("custom_cmd_template") or "").strip()
    if cmd_tpl:
        subprocess.run(["/bin/sh", "-c", cmd_tpl.format(message=shlex.quote(message))], check=False, timeout=30)


def run_biweekly_pipeline(cfg: dict[str, Any], force: bool = False) -> dict[str, Any]:
    data_dir = Path(str(cfg["data_dir"])).expanduser()
    state_yaml = ensure_data_layout(data_dir)
    today = date.today()
    today_s = today.isoformat()
    cadence_days = int(cfg.get("cadence_days") or 14)

    due, reason = check_due(state_yaml, today, cadence_days=cadence_days)
    if not due and not force:
        logger.info("跳过运行: %s", reason)
        return {"skipped": True, "reason": reason}

    work_dir = Path(tempfile.mkdtemp(prefix=f"mirror_read_{today_s}_"))
    inputs_dir = work_dir / "inputs"
    window_days = int(cfg.get("window_days") or 14)
    run_collection(cfg, inputs_dir, days=window_days)

    plan_json = work_dir / "plan.json"
    editor_prompt = f"""你正在执行双周共读荐书（2~3 本主轨 + 5 本副轨，共 7~8 本）的主编选书与导读撰写步骤。
请读取以下四个输入文件：
1. `{inputs_dir / 'cleaned_prompts.md'}`（近 {window_days} 天用户的真实 AI 会话提问）
2. `{inputs_dir / 'wechat_self_talks.md'}`（可选：近 {window_days} 天本人原创聊天与人生感悟切片）
3. `{inputs_dir / 'recent_workspace_files.txt'}`（近 {window_days} 天新建或更新的工作/笔记文档）
4. `{state_yaml}`（排除 `read_immunity_list` 与 `recommendation_batches` 已读/已推书目）

选书硬约束：
- 主轨 2~3 本（修“道”深读，简体中文译本豆瓣 >= 8.0）：
  - slot 1（必出）：偏决策心法 / 认知偏差 / 博弈心理
  - slot 2（必出）：偏客观世界演化规律 / 复杂系统 / 科学认识论 / 产业底层逻辑
  - slot 3（弹性触发「人生哲思席」，0 或 1 本）：仅当近 {window_days} 天语料中确实流露出独立于具体业务之外、有分量的人生感悟、压力与心性自由、时间感怀、家庭教育或处世底蕴探讨时，才激活 slot 3 增配 1 本（`slot3_triggered: true`）；若无独立人生新母题，严禁硬凑，只出 2 本（`slot3_triggered: false`）。
- 副轨 5 本（启“术”闲读/听书，简体中文版豆瓣 >= 8.0）：
  - 每一本必须 1:1 咬合近 {window_days} 天用户具体在推进的项目、主题或问题，严禁拿无关通用名人传记凑数。
  - 优先公司传记、产业人物传记、产业博弈史、顶尖实战者访谈；严禁教科书、工程设计手册或编程/金工教程。
  - 额外提供 3 本 `backup_secondary_books`，防某本在微信读书下架时自动替补。

将选书结果以 UTF-8 JSON 写入 `{plan_json}`：
{{
  "window": "YYYY-MM-DD ~ {today_s}",
  "slot3_triggered": false,
  "slot3_trigger_reason": "",
  "main_books": [
    {{
      "slot": 1,
      "short_title": "简短书名（不含副标题）",
      "full_title": "完整书名",
      "original_title": "英文原名（如有）",
      "author": "作者",
      "publisher": "出版社（豆瓣评分）",
      "dimension": "决策心法（具体子方向）",
      "download_query": "书名 作者",
      "why_markdown": "《为什么推荐这本书给你》完整正文：禁止流程报幕说明，禁止使用 - / 1. / > 列表或引用缩进，全部用顶格满宽自然段与 ## 小标题，映射 3-4 个近 {window_days} 天具体提问或感悟切片（不点名隐私他人姓名）"
    }}
  ],
  "secondary_books": [
    {{
      "title": "书名",
      "search_keyword": "微信读书检索关键词",
      "category": "传记/产业史类别",
      "author": "作者",
      "publisher": "出版社（豆瓣评分）",
      "matched_14d_work": "具体咬合哪项近 {window_days} 天工作/思考"
    }}
  ],
  "backup_secondary_books": []
}}"""

    llm_cfg = cfg.get("llm") or {}
    invoke_headless_agent(llm_cfg.get("editor") or {}, editor_prompt, work_dir, timeout_s=1500)
    if not plan_json.is_file():
        raise RuntimeError("主编模型未产出 plan.json")

    plan = json.loads(plan_json.read_text(encoding="utf-8"))
    main_books = validate_main_books_plan(plan)
    sec_candidates = list(plan.get("secondary_books") or []) + list(plan.get("backup_secondary_books") or [])

    verified_secondary: list[dict[str, Any]] = []
    seen_bids: set[str] = set()
    for require_free in (True, False):
        for cand in sec_candidates:
            if len(verified_secondary) >= 5:
                break
            kw = str(cand.get("search_keyword") or cand.get("title") or "").strip()
            hit = search_weread_live_book(kw)
            if hit and hit["bookId"] not in seen_bids and (hit["memberFree"] or not require_free):
                seen_bids.add(hit["bookId"])
                cand["weread_book_id"] = hit["bookId"]
                cand["weread_live_title"] = hit["title"]
                cand["weread_detail_url"] = hit["detailUrl"]
                cand["weread_status"] = "会员免费在架（电子书 + App AI 听书）" if hit["memberFree"] else "微信读书在架版"
                verified_secondary.append(cand)

    dl_tpl = str((cfg.get("book_source") or {}).get("download_cmd_template") or "")
    for mb in main_books:
        short_t = re.sub(r'[\\/:*?"<>|\s]+', "", str(mb["short_title"]))
        orig_epub = data_dir / "书库" / f"{short_t}.epub"
        resolve_or_download_epub(str(mb.get("download_query") or short_t), orig_epub, dl_tpl)
        mb["_orig_epub"] = orig_epub
        mb["_short_t"] = short_t

    omnibus_uploads: list[Path] = []
    bun_bin = shutil.which("bun") or str(Path("~/.bun/bin/bun").expanduser())
    ljg_skill_dir: Path | None = None
    for cand_sdir in ("~/.agents/skills/ljg-book", "~/.claude/skills/ljg-book", "~/.codex/skills/ljg-book", "~/.hermes/skills/ljg-book"):
        p = Path(cand_sdir).expanduser()
        if (p / "SKILL.md").is_file():
            ljg_skill_dir = p
            break
    ljg_validate = (ljg_skill_dir / "scripts" / "validate_note.ts") if ljg_skill_dir else Path("/nonexistent")

    for mb in main_books:
        short_t = mb["_short_t"]
        orig_epub = mb["_orig_epub"]
        book_wdir = work_dir / f"book_{short_t}"
        spine_json, full_txt = extract_epub_spine_and_text(orig_epub, book_wdir)

        why_md = data_dir / "拆书" / f"{short_t}_为什么推荐给你.md"
        why_md.write_text(str(mb["why_markdown"]).strip() + "\n", encoding="utf-8")

        ts_id = datetime.now().strftime("%Y%m%dT%H%M%S")
        book_md = data_dir / "拆书" / f"{ts_id}--拆书-{short_t}__book.md"
        cov_md = book_wdir / "coverage.md"
        toc_md = data_dir / "拆书" / f"{short_t}_目录结构与逐章摘要.md"
        ratings_json = book_wdir / "ratings.json"
        dossier_md = data_dir / "共读档案" / f"{short_t}.md"

        has_bun = Path(bun_bin).is_file() or shutil.which("bun") is not None
        val_instruction = (
            f"写完后运行 `{bun_bin} {ljg_validate} {book_md} --coverage {cov_md}` 并修正至 `\"ok\": true`。"
            if (ljg_validate.is_file() and has_bun)
            else "确保末节为 `# 读完后应发生的变化` 单一自然段，ASCII 图宽度 <= 80 列。"
        )
        ljg_lead = (
            f"请先阅读已安装的李继刚拆书技能 `{ljg_skill_dir / 'SKILL.md'}` 与 `{ljg_skill_dir / 'references' / 'coverage-map.md'}`，严格按其规范拆书；"
            if ljg_skill_dir
            else "若本机已安装 `ljg-book` skill，请先阅读其 `SKILL.md` 与 `references/coverage-map.md`；"
        )
        reader_prompt = f"""{ljg_lead}然后完整读取原书全文 `{full_txt}`、原书章节结构 `{spine_json}` 及个性化导读 `{why_md}`，写出以下文件：
1. `{book_md}`：整书认知重演拆书稿（保留原书具体事实、实验与推演链条，末节为 `# 读完后应发生的变化` 单一自然段）。
2. `{cov_md}`：配套覆盖与冷读检查记录 Markdown。{val_instruction}
3. `{toc_md}`：全书目录结构与逐章摘要（零流程报幕、零列表缩进，每章标题打上 `【★必读】`/`【☆选读】`/`【可略】`）。
4. `{ratings_json}`：对照 `{spine_json}` 中的 `href_rel_to_opf`，将原书每章主入口映射为 `"【★必读】"`、`"【☆选读】"` 或 `"【可略】"` 的纯 JSON 字典。
5. `{dossier_md}`：共读档案（包含四件套路径、核心镜鉴锚点与分层精读路标）。"""

        invoke_headless_agent(llm_cfg.get("reader") or {}, reader_prompt, book_wdir, timeout_s=2400)

        out_omnibus = data_dir / "电纸书" / f"合订本_{short_t}（拆书导读+全书原文）.epub"
        out_guide = data_dir / "电纸书" / f"拆书导读_{short_t}.epub"
        build_omnibus(
            orig_epub=str(orig_epub),
            title=short_t,
            why_md=str(why_md),
            book_md=str(book_md),
            toc_md=str(toc_md),
            ratings_json=str(ratings_json),
            out_omnibus=str(out_omnibus),
            out_guide=str(out_guide),
        )
        up_copy = work_dir / f"{short_t}（共读标星版）.epub"
        shutil.copy2(out_omnibus, up_copy)
        omnibus_uploads.append(up_copy)
        mb["_why_md"] = why_md
        mb["_book_md"] = book_md
        mb["_toc_md"] = toc_md
        mb["_out_omnibus"] = out_omnibus
        mb["_out_guide"] = out_guide
        mb["_dossier_md"] = dossier_md

    weread_cfg = cfg.get("weread") or {}
    deliver_res = deliver_books(weread_cfg, omnibus_uploads, verified_secondary, work_dir)

    rotate_ok = False
    rotate_note = ""
    if deliver_res["mode"] != "local-only":
        rot_kws = [f"{mb['_short_t']}（共读标星版）" for mb in main_books] + [
            str(b["weread_live_title"])[:10] for b in verified_secondary
        ]
        rotate_ok, rotate_note = rotate_weread_shelf(weread_cfg, rot_kws, work_dir / "rotator.json")

    state_data = yaml.safe_load(state_yaml.read_text(encoding="utf-8")) or {}
    next_due = (today + timedelta(days=cadence_days)).isoformat()
    state_data["updated_at"] = today_s
    sc = state_data.setdefault("schedule_config", {})
    sc["last_run_at"] = today_s
    sc["next_due_at"] = next_due
    state_data["active_main_books"] = [
        {
            "slot": mb["slot"],
            "dimension": mb["dimension"],
            "title": mb["full_title"],
            "author": mb["author"],
            "publisher": mb["publisher"],
            "started_at": today_s,
            "files": {
                "original_epub": str(mb["_orig_epub"]),
                "why_for_you_md": str(mb["_why_md"]),
                "breakdown_md": str(mb["_book_md"]),
                "toc_digest_md": str(mb["_toc_md"]),
                "eink_omnibus_epub": str(mb["_out_omnibus"]),
                "dossier_md": str(mb["_dossier_md"]),
            },
        }
        for mb in main_books
    ]
    batches = state_data.setdefault("recommendation_batches", [])
    batches.append(
        {
            "batch_id": f"{today_s}（第 {len(batches) + 1} 期）",
            "window": plan.get("window", today_s),
            "main_books": [{"title": f"{mb['_short_t']}（共读标星版）", "dimension": mb["dimension"]} for mb in main_books],
            "secondary_books": [{"title": b["weread_live_title"], "matched_14d_work": b.get("matched_14d_work", "")} for b in verified_secondary],
        }
    )
    state_yaml.write_text(yaml.safe_dump(state_data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    build_ledger_epub(str(state_yaml), str(data_dir / "电纸书" / "往期荐书台账.epub"))

    main_cnt = len(main_books)
    total_cnt = main_cnt + len(verified_secondary)
    slot3_tag = "，已触发「人生哲思席」" if main_cnt == 3 else ""
    msg = (
        f"📚【双周共读荐书 · {today_s} 已上新（{main_cnt} 主轨 + {len(verified_secondary)} 副轨）】\n"
        f"主轨深读（{main_cnt} 本 v4 标星合订本{slot3_tag}）：\n"
        + "\n".join(f"  • 《{mb['_short_t']}（共读标星版）》——{mb['dimension']}" for mb in main_books)
        + "\n副轨闲读/听书：\n"
        + "\n".join(f"  • 《{b['weread_live_title']}》——{b.get('matched_14d_work', '')}" for b in verified_secondary)
        + f"\n下次换书：{next_due}"
    )
    send_notification(cfg.get("notify") or {}, msg)
    return {"ok": True, "total_books": total_cnt, "rotate_ok": rotate_ok, "rotate_note": rotate_note, "next_due_at": next_due}


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    ap = argparse.ArgumentParser(prog="mirror-read", description="基于 AI 会话与聊天镜鉴的双轨共读荐书与电纸书合订本交付工具")
    ap.add_argument("--config", default="", help=f"配置文件路径（默认 {DEFAULT_CONFIG_PATH}）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="初始化配置文件与本地共读书库目录")

    p_col = sub.add_parser("collect", help="抽取近 N 天 AI Agent 提问、工作区文档与可选微信自发言语料")
    p_col.add_argument("--days", type=int, default=14)
    p_col.add_argument("--out-dir", default="")
    p_col.add_argument("--local-only", action="store_true")
    p_col.add_argument("--skip-wechat", action="store_true")
    p_col.add_argument("--dump-self-json", action="store_true")
    p_col.add_argument("--export-cache", default="", help="导出本机滚动离线会话缓存 JSON 到同步盘路径")

    p_ver = sub.add_parser("verify-weread", help="核验书籍在微信读书是否在架及是否会员免费")
    p_ver.add_argument("keywords", nargs="+")

    p_ext = sub.add_parser("extract-epub", help="提取原书 EPUB 的 OPF 章节结构 spine.json 与完整纯文本 full_book.txt")
    p_ext.add_argument("--epub", required=True)
    p_ext.add_argument("--out-dir", required=True)

    p_omni = sub.add_parser("build-omnibus", help="编译 v4 四合一共读标星版 EPUB（自动去死目录、双标星、灰度瘦身 <=3.9MB）")
    p_omni.add_argument("--orig-epub", required=True)
    p_omni.add_argument("--title", required=True)
    p_omni.add_argument("--why-md", required=True)
    p_omni.add_argument("--book-md", required=True)
    p_omni.add_argument("--toc-md", required=True)
    p_omni.add_argument("--ratings-json", required=True)
    p_omni.add_argument("--out-omnibus", required=True)
    p_omni.add_argument("--out-guide", default="")
    p_omni.add_argument("--max-mb", type=float, default=3.9)

    p_led = sub.add_parser("build-ledger", help="从书架状态.yaml 生成常驻「历史荐书」的《往期荐书台账.epub》")
    p_led.add_argument("--state-yaml", default="")
    p_led.add_argument("--out-epub", default="")

    sub.add_parser("login-weread", help="首次打开 Playwright 持久化浏览器扫码登录微信读书网页版")

    p_del = sub.add_parser("deliver-weread", help="上传主轨 EPUB 并可选将副轨书籍加入微信读书书架")
    p_del.add_argument("--epub", action="append", default=[], help="要上传的 EPUB 路径（可多次传入）")
    p_del.add_argument("--secondary-keyword", action="append", default=[], help="要核验并加入书架的副轨书名（可多次传入）")

    p_rot = sub.add_parser("rotate-shelf", help="macOS 纯后台零抢占调用 WeRead.app 完成「本周荐书/历史荐书」双分组轮换")
    p_rot.add_argument("keywords", nargs="+", help="移入「本周荐书」的当期书名关键词列表")

    p_run = sub.add_parser("run", help="执行完整双周共读荐书流水线（满足 14 天门禁自动运行，否则秒级跳过）")
    p_run.add_argument("--force", action="store_true", help="忽略 14 天间隔门禁立即执行一期")

    args = ap.parse_args(argv)
    cfg = load_config(args.config or None)

    if args.cmd == "init":
        cfg_dest = Path(args.config).expanduser() if args.config else DEFAULT_CONFIG_PATH
        cfg_dest.parent.mkdir(parents=True, exist_ok=True)
        example_src = Path(__file__).resolve().parent.parent / "config.example.yaml"
        if not cfg_dest.is_file() and example_src.is_file():
            shutil.copy2(example_src, cfg_dest)
            logger.info("已生成默认配置文件: %s", cfg_dest)
        data_dir = Path(str(cfg["data_dir"])).expanduser()
        st = ensure_data_layout(data_dir)
        build_ledger_epub(str(st), str(data_dir / "电纸书" / "往期荐书台账.epub"))
        print(json.dumps({"config": str(cfg_dest), "data_dir": str(data_dir), "state_yaml": str(st)}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "collect":
        if args.dump_self_json:
            from mirror_read.collect_sessions import collect_local_machine
            import socket as _sock
            logging.getLogger().setLevel(logging.ERROR)
            items = collect_local_machine(_sock.gethostname().split(".")[0] or "local", args.days)
            sys.stdout.write(json.dumps(items, ensure_ascii=False) + "\n")
            return 0
        if args.export_cache:
            export_offline_cache(args.export_cache, days=max(args.days, 21))
            return 0
        out_d = Path(args.out_dir).expanduser() if args.out_dir else Path(tempfile.mkdtemp(prefix="mirror_read_inputs_"))
        res = run_collection(cfg, out_d, days=args.days, local_only=args.local_only, skip_wechat=args.skip_wechat)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "verify-weread":
        results = [search_weread_live_book(kw) or {"keyword": kw, "found": False} for kw in args.keywords]
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "extract-epub":
        sp, ft = extract_epub_spine_and_text(args.epub, args.out_dir)
        print(json.dumps({"spine_json": str(sp), "full_book_txt": str(ft)}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "build-omnibus":
        mb_sz = build_omnibus(
            orig_epub=args.orig_epub,
            title=args.title,
            why_md=args.why_md,
            book_md=args.book_md,
            toc_md=args.toc_md,
            ratings_json=args.ratings_json,
            out_omnibus=args.out_omnibus,
            out_guide=args.out_guide,
            max_mb=args.max_mb,
        )
        print(json.dumps({"out_omnibus": args.out_omnibus, "size_mb": round(mb_sz, 3)}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "build-ledger":
        data_dir = Path(str(cfg["data_dir"])).expanduser()
        st_p = args.state_yaml or str(ensure_data_layout(data_dir))
        out_p = args.out_epub or str(data_dir / "电纸书" / "往期荐书台账.epub")
        sz = build_ledger_epub(st_p, out_p)
        print(json.dumps({"out_epub": out_p, "size_mb": round(sz, 4)}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "login-weread":
        prof = Path(str((cfg.get("weread") or {}).get("browser_profile_dir") or "~/.config/mirror-read/weread-browser")).expanduser()
        login_weread_browser(prof)
        return 0

    if args.cmd == "deliver-weread":
        epubs = [Path(p).expanduser().resolve() for p in args.epub]
        sec_books = []
        for kw in args.secondary_keyword:
            hit = search_weread_live_book(kw)
            if hit:
                sec_books.append(hit)
        wdir = Path(tempfile.mkdtemp(prefix="mirror_read_deliver_"))
        res = deliver_books(cfg.get("weread") or {}, epubs, sec_books, wdir)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "rotate-shelf":
        out_j = Path(tempfile.mktemp(prefix="mirror_read_rot_", suffix=".json"))
        ok, note = rotate_weread_shelf(cfg.get("weread") or {}, args.keywords, out_j)
        print(json.dumps({"ok": ok, "note": note}, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    if args.cmd == "run":
        res = run_biweekly_pipeline(cfg, force=args.force)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
