#!/usr/bin/env python3
"""Strict task preflight without exposing credential values."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

SKILL = Path("/root/.codex/skills/netease-finance-topic-ops")
DEEPSEEK_ENV = Path(os.environ.get(
    "DEEPSEEK_ENV_FILE",
    Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    / "netease-finance-topic-ops" / "deepseek.env",
))


def deepseek_key() -> str:
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if key or not DEEPSEEK_ENV.is_file():
        return key
    for raw in DEEPSEEK_ENV.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("export " ):
            line = line[7:].strip()
        if line.startswith("DEEPSEEK_API_KEY="):
            return line.split("=", 1)[1].strip().strip("'\"")
    return ""


def main() -> None:
    failures: list[str] = []
    runtime_env = os.environ.copy()
    runtime_env.setdefault("HOME", str(Path.home()))
    runtime_env.setdefault("USER", "root")
    runtime_env.setdefault("LOGNAME", runtime_env["USER"])
    runtime_env.setdefault("SHELL", "/bin/bash")
    required_bins = [
        str(Path.home() / ".tencent-news-cli" / "bin"),
        str(Path.home() / ".local" / "bin"),
    ]
    current_path = runtime_env.get("PATH", "")
    runtime_env["PATH"] = os.pathsep.join([*required_bins, current_path])
    ensure = subprocess.run(
        ["/usr/bin/python3", str(SKILL / "scripts/ensure_ready.py"),
         "--node-executable", "/usr/bin/node"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=180, check=False, env=runtime_env,
    )
    if ensure.returncode != 0:
        failures.append("腾讯新闻 CLI、API Key 或选题运行依赖未通过严格预检")
    else:
        tencent = subprocess.run(
            ["sh", str(SKILL.parent / "tencent-news" / "scripts/run-cli.sh"),
             "search", "财经", "--limit", "1"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, check=False, env=runtime_env,
        )
        if tencent.returncode != 0 or "共 1 条搜索结果" not in tencent.stdout:
            failures.append("腾讯新闻 CLI 真实搜索未返回结果")

    key = deepseek_key()
    deepseek = {"configured": bool(key), "authenticated": False}
    if not key:
        failures.append(f"DeepSeek API Key 未配置（检查位置：{DEEPSEEK_ENV}）")
    else:
        try:
            request = Request(
                "https://api.deepseek.com/models",
                headers={"Authorization": f"Bearer {key}"},
            )
            with urlopen(request, timeout=20) as response:
                deepseek["authenticated"] = response.status == 200
                if response.status != 200:
                    failures.append(f"DeepSeek API 鉴权失败（HTTP {response.status}）")
        except HTTPError as exc:
            failures.append(f"DeepSeek API 鉴权失败（HTTP {exc.code}）")
        except (URLError, TimeoutError) as exc:
            failures.append(f"DeepSeek API 连通性检查失败（{type(exc).__name__}）")

    result = {
        "ready": not failures,
        "tencent_and_runtime_ready": not any("腾讯新闻" in item for item in failures),
        "deepseek": deepseek,
        "failures": failures,
    }
    print(json.dumps(result, ensure_ascii=False))
    if failures:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
