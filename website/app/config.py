"""配置加载与路径工具。配置文件为项目根目录 config.yaml，缺省值见 DEFAULTS。"""
import copy
import glob
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import yaml

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(BASE_DIR, "config.yaml")

DEFAULTS = {
    "site": {"host": "127.0.0.1", "port": 8000, "timezone": "Asia/Shanghai"},
    "repo": {
        "path": "/opt/netease-finance-topic-ops",
        "ledger_db": "topic-ledger.sqlite",
        "outputs_dir": "outputs",
    },
    "codex": {
        "command": "codex exec",
        "extra_args": [],
        "preflight_command": "",
        "timeout_sec": 5400,
        "retry_once": True,
    },
    "schedule": {"cron": "0 6 * * *"},
    "website_data": "./website-data",
}

_cache = None


def _merge(base: dict, override: dict) -> dict:
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def load() -> dict:
    data = {}
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    return _merge(copy.deepcopy(DEFAULTS), data)


def get() -> dict:
    global _cache
    if _cache is None:
        _cache = load()
    return _cache


def save(new_cfg: dict) -> dict:
    """在当前配置上合并更新并原子写回，避免部分表单重置未展示字段。"""
    global _cache
    merged = _merge(copy.deepcopy(get()), new_cfg or {})
    tmp_path = CONFIG_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(merged, f, allow_unicode=True, sort_keys=False)
    os.replace(tmp_path, CONFIG_PATH)
    _cache = merged
    return merged


# ---------- 路径 ----------

def repo_path() -> str:
    return os.path.expanduser(get()["repo"]["path"])


def configured_ledger_db_path() -> str:
    p = get()["repo"]["ledger_db"]
    return p if os.path.isabs(p) else os.path.join(repo_path(), p)


def ledger_db_path(date_str: str = "") -> str:
    """Resolve a dated delivery ledger, with the configured path as legacy fallback."""
    if date_str:
        expected = os.path.join(outputs_dir(date_str), "delivery", "topic-ledger.sqlite")
        if os.path.isfile(expected):
            return expected
        matches = sorted(glob.glob(
            os.path.join(outputs_dir(date_str), "**", "topic-ledger.sqlite"), recursive=True
        ))
        return matches[0] if matches else expected

    matches = sorted(glob.glob(
        os.path.join(outputs_root(), "????-??-??", "**", "topic-ledger.sqlite"), recursive=True
    ))
    return matches[-1] if matches else configured_ledger_db_path()


def outputs_root() -> str:
    return os.path.join(repo_path(), get()["repo"]["outputs_dir"])


def outputs_dir(date_str: str) -> str:
    return os.path.join(outputs_root(), date_str)


def preflight_command() -> list[str]:
    """Return the configured runtime preflight command."""
    import shlex
    raw = str(get()["codex"].get("preflight_command") or "").strip()
    return shlex.split(raw) if raw else []


def website_dir() -> str:
    p = get()["website_data"]
    p = p if os.path.isabs(p) else os.path.join(BASE_DIR, p)
    os.makedirs(p, exist_ok=True)
    return p


def website_db_path() -> str:
    return os.path.join(website_dir(), "website.db")


def logs_dir() -> str:
    p = os.path.join(website_dir(), "logs")
    os.makedirs(p, exist_ok=True)
    return p


# ---------- 时间 ----------

def tz() -> ZoneInfo:
    return ZoneInfo(get()["site"]["timezone"])


def now() -> datetime:
    return datetime.now(tz())


def now_iso() -> str:
    return now().isoformat(timespec="seconds")


def today() -> str:
    return now().strftime("%Y-%m-%d")
