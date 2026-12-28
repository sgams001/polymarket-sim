"""跨进程小对象 TTL 文件缓存（Gamma 事件、CLOB 报价共用）。

每个 key 一个 JSON 文件：data/cache/<name>.json，内容 {ts, value}。
auto 与 sim 是不同进程，靠文件缓存避免同一 T-30 窗口内重复请求。
"""

import json
import os
import time
from pathlib import Path

from . import config

DIR = Path(config.ROOT) / "data" / "cache"
PRUNE_AGE = 24 * 3600
PRUNE_EVERY = 600
_last_prune = 0.0


def get(name, max_age):
    try:
        payload = json.loads((DIR / f"{name}.json").read_text(encoding="utf-8"))
        if time.time() - float(payload.get("ts") or 0) <= max_age:
            return payload.get("value")
    except (OSError, ValueError, TypeError):
        pass
    return None


def put(name, value):
    global _last_prune
    try:
        DIR.mkdir(parents=True, exist_ok=True)
        tmp = DIR / f"{name}.{os.getpid()}.tmp"
        tmp.write_text(
            json.dumps({"ts": time.time(), "value": value}, ensure_ascii=False),
            encoding="utf-8",
        )
        tmp.replace(DIR / f"{name}.json")
    except OSError:
        return
    now = time.time()
    if now - _last_prune > PRUNE_EVERY:
        _last_prune = now
        _prune(now)


def _prune(now):
    try:
        for entry in DIR.iterdir():
            try:
                if now - entry.stat().st_mtime > PRUNE_AGE:
                    entry.unlink()
            except OSError:
                continue
    except OSError:
        pass
