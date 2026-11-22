"""配置读取：只认环境变量，不在代码里写死任何密钥。

本地开发从项目根的 .env 读；评测环境直接注入环境变量即可。
"""
from __future__ import annotations

import os
from pathlib import Path


def load_env(path: Path) -> None:
    """极简 .env 解析：KEY=VALUE，忽略注释；已存在的环境变量优先。"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def model_settings() -> dict:
    return {
        "api_key": os.environ.get("apikey") or os.environ.get("OPENAI_API_KEY") or "",
        "base_url": os.environ.get("base_url") or os.environ.get("OPENAI_BASE_URL") or "",
        "model": os.environ.get("model_name") or os.environ.get("OPENAI_MODEL") or "",
    }
