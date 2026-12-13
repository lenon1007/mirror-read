"""Configuration loader and shelf-state initializer for mirror-read."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_PATH = Path("~/.config/mirror-read/config.yaml").expanduser()

DEFAULT_CONFIG: dict[str, Any] = {
    "data_dir": "~/Documents/MirrorRead",
    "window_days": 14,
    "cadence_days": 14,
    "workspace_dirs": [],
    "remote_sources": {
        "openclaw_ssh_hosts": [],
        "peer_ssh_hosts": [],
        "offline_cache_files": [],
    },
    "wechat_wuuud": {
        "enabled": False,
        "base_url": "http://127.0.0.1:19000",
        "token_env": "WUUUD_API_TOKEN",
        "token_file": "",
        "skip_chat_regex": "(?:VIP|客服|通知|快递|外卖)",
        "skip_message_domains": [],
    },
    "book_source": {
        "download_cmd_template": "",
    },
    "llm": {
        "editor": {
            "engine": "claude",
            "model": "",
            "effort": "",
        },
        "reader": {
            "engine": "claude",
            "model": "",
            "effort": "",
        },
    },
    "weread": {
        "delivery_mode": "playwright",
        "browser_profile_dir": "~/.config/mirror-read/weread-browser",
        "cloud_relay_script": "~/.agents/skills/cloud-agent-relay/scripts/cloud_dispatch.py",
        "cloud_relay_target": "grokbot",
        "rotator_app": "~/Applications/WeReadRotator.app",
        "active_folder": "本周荐书",
        "archive_folder": "历史荐书",
    },
    "notify": {
        "webhook_url_env": "",
        "custom_cmd_template": "",
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = v
    return merged


def load_config(config_path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Load YAML configuration safely and merge onto defaults."""
    p = Path(config_path).expanduser() if config_path else DEFAULT_CONFIG_PATH
    if not p.is_file():
        return dict(DEFAULT_CONFIG)
    try:
        loaded = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise RuntimeError(f"配置文件 YAML 解析失败 ({p}): {exc}") from exc
    if not isinstance(loaded, dict):
        raise ValueError(f"配置文件顶层必须是字典 ({p})")
    return _deep_merge(DEFAULT_CONFIG, loaded)


def ensure_data_layout(data_dir: Path) -> Path:
    """Create standard reading data folders and initialize shelf_state.yaml if missing."""
    for sub in ("书库", "拆书", "电纸书", "共读档案", "缓存"):
        (data_dir / sub).mkdir(parents=True, exist_ok=True)

    state_yaml = data_dir / "书架状态.yaml"
    if not state_yaml.is_file():
        today_s = date.today().isoformat()
        initial_state: dict[str, Any] = {
            "updated_at": today_s,
            "schedule_config": {
                "cadence_weeks": 2,
                "every_days": 14,
                "batch_size": "7~8",
                "composition": (
                    "主轨 2~3 本（槽位1 决策心法 + 槽位2 客观世界规律 常规必出；"
                    "槽位3 人生哲思席仅在近14天语料出现鲜明非业务人生感悟时按需激活） + "
                    "副轨 5 本（1:1 咬合近14天真实项目/主题的传记、产业史或实战访谈，微信读书在架版）"
                ),
                "last_run_at": "",
                "next_due_at": today_s,
            },
            "active_main_books": [],
            "read_immunity_list": [],
            "candidate_pool": [],
            "tactical_leisure_list": {
                "updated_at": today_s,
                "window": "",
                "weread_shelf_synced": False,
                "books": [],
            },
            "recommendation_batches": [],
        }
        state_yaml.write_text(
            yaml.safe_dump(initial_state, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
    return state_yaml
