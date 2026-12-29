#!/usr/bin/env python3
"""GitHub Actions 长驻模拟 worker：内部约 2 分钟一个 tick，状态变化才提交，页面数据变化时派发 Pages 部署。"""

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts import export_stats, refresh_matches, sim_tick_github  # noqa: E402
from trade import config  # noqa: E402

BOT_NAME = "github-actions[bot]"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
SYNC_PATHS = ("state/trade.db", "site/data", "data/matches.json", "data/zh-dict.json")


class RateLimitedLog:
    """同类失败按间隔限流输出到 stderr。"""

    def __init__(self, interval=600):
        self.interval = float(interval)
        self.last = {}

    def error(self, key, message):
        now = time.monotonic()
        if now - self.last.get(key, -10**9) < self.interval:
            return
        self.last[key] = now
        print(message, file=sys.stderr, flush=True)

    def __call__(self, message):
        self.error(message.split(":", 1)[0], message)


def _hash(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _state_fingerprint():
    db = Path(config.DB_PATH) if Path(config.DB_PATH).is_absolute() else ROOT / config.DB_PATH
    parts = [_hash(db), _hash(refresh_matches.MATCHES)]
    for name in ("4plus25", "ruleliq", "fav", "fav_dir"):
        parts.append(_hash(export_stats.SITE_DATA / f"{name}.json"))
    return tuple(parts)


def _git(*args, check=True, timeout=120):
    proc = subprocess.run(
        ["git", *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc


def sync(branch="main"):
    """提交状态/页面数据并在必要时推送；返回本次提交的路径列表。"""
    _git("add", "--", *SYNC_PATHS)
    staged = _git("diff", "--cached", "--quiet", check=False)
    if staged.returncode == 0:
        return []
    paths = [line for line in _git("diff", "--cached", "--name-only").stdout.splitlines() if line]
    message = "sim: update state"
    _git(
        "-c", f"user.name={BOT_NAME}",
        "-c", f"user.email={BOT_EMAIL}",
        "commit", "-m", message,
    )
    last = None
    for attempt in range(3):
        push = _git("push", "origin", f"HEAD:{branch}", check=False, timeout=120)
        if push.returncode == 0:
            return paths
        last = push.stderr.strip() or push.stdout.strip()
        pull = _git("pull", "--rebase", "--autostash", "origin", branch, check=False, timeout=120)
        if pull.returncode != 0:
            _git("rebase", "--abort", check=False)
            last = pull.stderr.strip() or last
            time.sleep(2 * (attempt + 1))
            continue
    raise RuntimeError(f"git push failed: {last}")


def dispatch_workflow(repo, branch="main", workflow="worker.yml", token=""):
    if not repo or not token:
        raise RuntimeError("missing repo/token for workflow dispatch")
    url = f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/dispatches"
    data = json.dumps({"ref": branch}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "pm-sim-worker/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        resp.read()


def run_cycle(now=None, log=None, do_sync=True, branch="main", refresh_interval=1800, last_refresh=None, repo="", token=""):
    """执行一次刷新+模型 tick+导出+按需同步+Pages 派发，返回 (stats_changed, refreshed, result, last_refresh)。"""
    log = log or RateLimitedLog()
    now = now or datetime.now(timezone.utc)
    mono = time.monotonic()
    refreshed = False
    if last_refresh is None or mono - last_refresh >= refresh_interval:
        last_refresh_val = mono
        try:
            refreshed = refresh_matches.refresh()
        except Exception as exc:  # noqa: BLE001
            log.error("refresh_matches", f"[worker] refresh matches: {exc}")
    else:
        last_refresh_val = last_refresh
    before = _state_fingerprint()
    result = sim_tick_github.run(now=now, log=log)
    changed = export_stats.export()
    after = _state_fingerprint()
    if do_sync and (changed or refreshed or before != after):
        try:
            paths = sync(branch)
        except Exception as exc:  # noqa: BLE001
            log.error("sync", f"[worker] sync: {exc}")
        else:
            if any(path.startswith("site/data/") for path in paths):
                try:
                    if not repo or not token:
                        raise RuntimeError("missing repo/token for pages dispatch")
                    dispatch_workflow(repo, branch, "pages.yml", token)
                except Exception as exc:  # noqa: BLE001
                    log.error("pages", f"[worker] pages dispatch: {exc}")
    return changed, refreshed, result, last_refresh_val


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--budget-minutes", type=float, default=float(os.environ.get("WORKER_BUDGET_MINUTES", "330")))
    parser.add_argument("--tick-seconds", type=float, default=float(os.environ.get("WORKER_TICK_SECONDS", "120")))
    parser.add_argument("--once", action="store_true", help="only run one cycle")
    parser.add_argument("--no-sync", action="store_true", help="do not git commit/push")
    parser.add_argument("--no-dispatch", action="store_true", help="do not self-dispatch next worker")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--branch", default=os.environ.get("GITHUB_REF_NAME", "main"))
    parser.add_argument("--workflow", default=os.environ.get("WORKER_WORKFLOW", "worker.yml"))
    parser.add_argument("--verbose", action="store_true", default=os.environ.get("WORKER_VERBOSE") == "1")
    args = parser.parse_args(argv)

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    log = RateLimitedLog(interval=float(os.environ.get("WORKER_LOG_INTERVAL", "600")))
    refresh_interval = float(os.environ.get("MATCHES_REFRESH_SECONDS", "1800"))

    if args.once:
        _, _, result, _ = run_cycle(
            log=log,
            do_sync=not args.no_sync,
            branch=args.branch,
            refresh_interval=refresh_interval,
            repo=args.repo,
            token=token,
        )
        if any("error" in value for value in result.values()):
            return 1
        return 0

    stop = threading.Event()

    def handle(signum, _frame):
        stop.set()

    try:
        signal.signal(signal.SIGTERM, handle)
        signal.signal(signal.SIGINT, handle)
    except (ValueError, OSError):
        pass

    start = time.monotonic()
    deadline = start + max(0.0, args.budget_minutes) * 60.0
    next_tick = start
    last_refresh = None
    tick_count = 0
    if args.verbose:
        print(f"[worker] start repo={args.repo} branch={args.branch} budget={args.budget_minutes}m", file=sys.stderr, flush=True)
    while not stop.is_set():
        mono = time.monotonic()
        if mono >= deadline:
            break
        if mono < next_tick:
            stop.wait(min(next_tick - mono, max(0.0, deadline - mono)))
            continue
        _, _, _, last_refresh = run_cycle(
            log=log,
            do_sync=not args.no_sync,
            branch=args.branch,
            refresh_interval=refresh_interval,
            last_refresh=last_refresh,
            repo=args.repo,
            token=token,
        )
        tick_count += 1
        next_tick = max(time.monotonic() + 1.0, next_tick + max(1.0, args.tick_seconds))

    if not stop.is_set() and not args.no_dispatch:
        try:
            dispatch_workflow(args.repo, args.branch, args.workflow, token)
        except Exception as exc:  # noqa: BLE001
            log.error("dispatch", f"[worker] self-dispatch: {exc}")
    if args.verbose:
        print(f"[worker] exit ticks={tick_count}", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
