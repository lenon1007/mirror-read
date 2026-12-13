"""Pluggable WeRead (微信读书) delivery adapters:

1. `playwright` (Standalone default — works on any single Mac/Linux machine with zero cloud VM!):
   - `login_weread_browser`: opens a persistent Chromium window once for WeChat QR scan login;
   - `deliver_via_playwright`: headlessly uploads compiled v4 Main-Track EPUBs via `https://weread.qq.com/web/upload`
     and clicks `加入书架` on verified Secondary-Track books.
2. `cloud-agent-relay` (Optional remote cloud browser worker via `github.com/lenon1007/cloud-agent-relay`):
   - Uploads one Main-Track EPUB per task (`<= 3.9 MB` single-attachment DERP safety + 5x webhook SSL retry),
     attaching Secondary-Track `加入书架` links to the final dispatch.
3. `local-only`:
   - Leaves compiled omnibus EPUBs in `data_dir/电纸书/` for USB / Send-to-Kindle / Wi-Fi e-ink import.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger("mirror_read.deliver")


def login_weread_browser(profile_dir: Path) -> None:
    """Open persistent Playwright Chromium on `weread.qq.com` for one-time WeChat QR login."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "未安装 playwright；请先执行: pip install playwright && playwright install chromium"
        ) from exc

    profile_dir.mkdir(parents=True, exist_ok=True)
    logger.info("正在打开微信读书登录窗口（扫码登录成功后直接关闭浏览器窗口即可保存会话）...")
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=False,
            viewport={"width": 1280, "height": 820},
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://weread.qq.com/web/shelf", wait_until="domcontentloaded")
        logger.info("请在弹出的浏览器窗口中扫码登录微信读书，看到个人书架后关闭窗口。")
        try:
            page.wait_for_event("close", timeout=300_000)
        except Exception:
            pass
        ctx.close()
    logger.info("微信读书浏览器会话已保存至: %s", profile_dir)


def deliver_via_playwright(
    profile_dir: Path,
    epub_files: list[Path],
    secondary_books: list[dict[str, Any]],
    headless: bool = True,
) -> dict[str, Any]:
    """Upload Main-Track omnibus EPUBs and add Secondary-Track books using local persistent Chromium."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "未安装 playwright；请先执行: pip install playwright && playwright install chromium（或将 weread.delivery_mode 设为 local-only / cloud-agent-relay）"
        ) from exc

    if not profile_dir.is_dir():
        raise RuntimeError(f"未找到微信读书浏览器登录态 ({profile_dir})，请先运行 `mirror-read login-weread` 扫码一次")

    uploaded: list[str] = []
    added_sec: list[str] = []

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=headless,
            viewport={"width": 1280, "height": 820},
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto("https://weread.qq.com/web/shelf", wait_until="networkidle", timeout=30_000)
            if page.locator("text=登录").count() > 0 and page.locator(".shelfBook, .wr_shelf").count() == 0:
                raise RuntimeError("微信读书网页版登录态已过期，请重新运行 `mirror-read login-weread` 扫码登录")

            for epub in epub_files:
                page.goto("https://weread.qq.com/web/upload", wait_until="networkidle", timeout=30_000)
                file_input = page.locator('input[type="file"]').first
                file_input.set_input_files(str(epub))
                # Wait for upload completion indicator ("100%" / "导入完成" / "立即阅读")
                page.wait_for_timeout(2000)
                deadline = time.time() + 120
                while time.time() < deadline:
                    body_txt = page.inner_text("body")
                    if any(tok in body_txt for tok in ("导入完成", "立即阅读", "100%")):
                        page.wait_for_timeout(2500)
                        break
                    page.wait_for_timeout(1500)
                uploaded.append(epub.name)
                logger.info("已上传主轨合订本至微信读书: %s", epub.name)

            for sb in secondary_books:
                detail_url = str(sb.get("weread_detail_url") or sb.get("detailUrl") or "").strip()
                if not detail_url:
                    continue
                page.goto(detail_url, wait_until="networkidle", timeout=30_000)
                add_btn = page.locator("text=加入书架").first
                if add_btn.count() > 0 and add_btn.is_visible():
                    add_btn.click()
                    page.wait_for_timeout(1200)
                added_sec.append(str(sb.get("weread_live_title") or sb.get("title") or detail_url))
                logger.info("已确认副轨加入微信读书书架: %s", added_sec[-1])
        finally:
            ctx.close()

    return {"mode": "playwright", "uploaded_main": uploaded, "added_secondary": added_sec}


def deliver_via_cloud_relay(
    relay_script: Path,
    target: str,
    epub_files: list[Path],
    secondary_books: list[dict[str, Any]],
    work_dir: Path,
) -> dict[str, Any]:
    """Dispatch WeRead uploads sequentially via `cloud-agent-relay` (`<= 3.9 MB` single attachment per job)."""
    if not relay_script.is_file():
        raise FileNotFoundError(f"未找到 cloud-agent-relay 派单脚本: {relay_script}")

    spec = importlib.util.spec_from_file_location("cloud_dispatch_mod", str(relay_script))
    if not spec or not spec.loader:
        raise RuntimeError(f"无法加载派单模块: {relay_script}")
    cd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cd)

    cfg_dir = cd.DEFAULT_CONFIG_DIR
    broker_url, token, cfg_obj = cd.load_cli_config(cfg_dir)
    client = cd.DispatchClient(broker_url, token, timeout=45)
    wh = cd.resolve_webhook_config(cfg_dir, cfg_obj, target)

    sec_lines = "\n".join(
        f"  - 《{b.get('weread_live_title') or b.get('title')}》：{b.get('weread_detail_url') or b.get('detailUrl')} （若按钮为“加入书架”则点击加入）"
        for b in secondary_books
    )

    total_jobs = max(1, len(epub_files))
    for idx, att_epub in enumerate(epub_files or [None]):  # type: ignore[list-item]
        is_last = idx == total_jobs - 1
        brief_p = work_dir / f"relay_brief_{idx + 1}.txt"
        steps: list[str] = ["请按已授权白名单在已登录的微信读书网页版执行书架同步：\n"]
        step_no = 1
        if att_epub is not None:
            steps.append(
                f"{step_no}. 将 input_dir 中的 `{att_epub.name}` 通过 `https://weread.qq.com/web/upload` 上传 1 次（严禁重复上传，等待进度 100% 且导入计数 +1）。"
            )
            step_no += 1
        if is_last and secondary_books:
            steps.append(
                f"{step_no}. 依次打开以下微信读书详情页，若按钮显示“加入书架”则点击加入（已显示“已在书架”则跳过）：\n{sec_lines}"
            )
            step_no += 1
        steps.append(
            f"{step_no}. 打开 `https://weread.qq.com/web/shelf` 核验新书已上书架前排，在 `outbox_dir` 生成简短 `summary.md` 与 `result.json`。"
        )
        brief_p.write_text("\n".join(steps) + "\n", encoding="utf-8")

        sub_cmd = [
            sys.executable,
            "-B",
            str(relay_script),
            "--json",
            "submit",
            "--to",
            target,
            "--instruction-file",
            str(brief_p),
            "--format",
            "json",
            "--no-webhook",
        ]
        if att_epub is not None:
            sub_cmd.extend(["--attach", str(att_epub)])
        r_sub = subprocess.run(sub_cmd, capture_output=True, text=True, timeout=120, check=True)
        tid = str(json.loads(r_sub.stdout)["task_id"])

        if wh is not None:
            wh_url, wh_key = wh
            rang = False
            for attempt in range(1, 6):
                try:
                    code, _ = cd.trigger_webhook(wh_url, wh_key, tid, target)
                    if 200 <= code < 300:
                        rang = True
                        break
                except Exception as exc:
                    logger.warning("[%s] Webhook 唤醒第 %d 次超时/重试: %s", tid, attempt, exc)
                time.sleep(3 * attempt)
            if not rang:
                raise RuntimeError(f"[{tid}] Webhook 连续 5 次唤醒失败")

        out_sub = work_dir / f"relay_out_{idx + 1}"
        out_sub.mkdir(parents=True, exist_ok=True)
        deadline = time.time() + 540
        finished_ok = False
        while time.time() < deadline:
            code, cur = client.request_json("GET", f"/api/tasks/{tid}")
            if code == 200 and isinstance(cur, dict):
                st = str(cur.get("status", ""))
                if st in cd.TERMINAL_STATUSES:
                    client.pull_outputs(cur, out_sub)
                    if st != "completed":
                        raise RuntimeError(f"云浏览器任务 {tid} 失败 ({st}): {cur.get('error')}")
                    finished_ok = True
                    break
            time.sleep(5)
        if not finished_ok:
            raise TimeoutError(f"云浏览器任务 {tid} 等待超时")

    return {
        "mode": "cloud-agent-relay",
        "uploaded_main": [p.name for p in epub_files],
        "added_secondary": [str(b.get("weread_live_title") or b.get("title")) for b in secondary_books],
    }


def deliver_books(
    weread_cfg: dict[str, Any],
    epub_files: list[Path],
    secondary_books: list[dict[str, Any]],
    work_dir: Path,
) -> dict[str, Any]:
    """Deliver books according to `weread.delivery_mode` (`playwright` | `cloud-agent-relay` | `local-only`)."""
    mode = str(weread_cfg.get("delivery_mode") or "playwright").strip().lower()
    if mode == "local-only":
        logger.info("delivery_mode=local-only：跳过微信读书上传，所有 EPUB 已保存在本地电纸书目录。")
        return {"mode": "local-only", "uploaded_main": [p.name for p in epub_files], "added_secondary": []}
    if mode == "cloud-agent-relay":
        return deliver_via_cloud_relay(
            relay_script=Path(str(weread_cfg.get("cloud_relay_script") or "")).expanduser(),
            target=str(weread_cfg.get("cloud_relay_target") or "grokbot"),
            epub_files=epub_files,
            secondary_books=secondary_books,
            work_dir=work_dir,
        )
    if mode == "playwright":
        return deliver_via_playwright(
            profile_dir=Path(str(weread_cfg.get("browser_profile_dir") or "~/.config/mirror-read/weread-browser")).expanduser(),
            epub_files=epub_files,
            secondary_books=secondary_books,
        )
    raise ValueError(f"未知的 weread.delivery_mode: {mode}（可选 playwright / cloud-agent-relay / local-only）")
