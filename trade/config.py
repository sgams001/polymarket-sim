import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


GAMMA = env("PM_GAMMA", "https://gamma-api.polymarket.com")
CLOB = env("PM_CLOB", "https://clob.polymarket.com")

TTG4_BASE = env("TTG4_BASE", "http://43.139.17.37/ttg4")
TTG4_USER = env("TTG4_USER")
TTG4_PASS = env("TTG4_PASS")

O25_FEED = env("O25_FEED", "http://43.139.17.37/data/matches.json")

DB_PATH = env("TRADE_DB", str(ROOT / "state" / "trade.db"))
PRICE_LINES = tuple(x.strip() for x in env("TRADE_LINES", "2.5").split(",") if x.strip())
# 4plus25：TTG4 4+ strict/core，只买大2.5，且买价在 [MIN, MAX] 内（含端点）
FOURPLUS25_MIN = float(env("FOURPLUS25_MIN", "0.70") or 0.70)
FOURPLUS25_MAX = float(env("FOURPLUS25_MAX", "0.80") or 0.80)
ONLINE_TRANSLATE = env("TRADE_TRANSLATE", "0").lower() not in ("0", "false", "no")
SIM_STAKE = float(env("SIM_STAKE", "10") or 10)

SIGNAL_TTL = float(env("TRADE_SIGNAL_TTL", "120") or 120)
DISCOVER_TTL = float(env("TRADE_DISCOVER_TTL", "120") or 120)
BOOK_TTL = float(env("TRADE_BOOK_TTL", "60") or 60)

# 热门端（Favorite-Longshot）1X2 模拟：只买热门端 YES
FAV_ENABLE = env("FAV_ENABLE", "1").lower() not in ("0", "false", "no")
FAV_LEAGUES = tuple(
    x.strip()
    for x in env("FAV_LEAGUES", "Premier League,La Liga,Serie A,Ligue 1").split(",")
    if x.strip()
)
# 1=不再按 FAV_LEAGUES 过滤，参考板里符合的全做
FAV_ALL_LEAGUES = env("FAV_ALL_LEAGUES", "1").lower() in ("1", "true", "yes")
FAV_MIN = float(env("FAV_MIN", "0.45") or 0.45)
FAV_MAX = float(env("FAV_MAX", "0.85") or 0.85)
# fav_dir 方向筛选：主队中间价 0.55–<0.65，客队强热门 ≥0.65（仍受 FAV_MIN/FAV_MAX 约束）
FAV_DIR_HOME_MIN = float(env("FAV_DIR_HOME_MIN", "0.55") or 0.55)
FAV_DIR_HOME_MAX = float(env("FAV_DIR_HOME_MAX", "0.65") or 0.65)
FAV_DIR_AWAY_MIN = float(env("FAV_DIR_AWAY_MIN", "0.65") or 0.65)
FAV_STAKE = float(env("FAV_STAKE", str(SIM_STAKE)) or SIM_STAKE)
# combo-kit 热门参考板（http(s) 或本地文件）
FAV_BOARD = env("FAV_BOARD", "http://43.139.17.37/data/fav-board.json")
FAV_BOARD_TTL = float(env("FAV_BOARD_TTL", "120") or 120)
# 参考线新鲜度阈值（分钟）：仅供 favboard/诊断脚本标记
FAV_RAW_MAX_AGE = float(env("FAV_RAW_MAX_AGE", "90") or 90)
FAV_BOARD_MAX_AGE = float(env("FAV_BOARD_MAX_AGE", "30") or 30)

# O/U 规则模拟 ruleliq：p2.5 0.70–0.90 且 p3.5≥0.50，只买 2.5，T-30 锁价；
# 不限联赛，按 Gamma 流动性（RULE_LIQ_MIN）过滤。
RULE_ENABLE = env("RULE_ENABLE", "1").lower() not in ("0", "false", "no")
RULE_MIN_25 = float(env("RULE_MIN_25", "0.70") or 0.70)
RULE_MAX_25 = float(env("RULE_MAX_25", "0.90") or 0.90)
RULE_MIN_35 = float(env("RULE_MIN_35", "0.50") or 0.50)
RULE_MIN_DIFF = float(env("RULE_MIN_DIFF", "0.05") or 0.05)
RULE_MAX_DIFF = float(env("RULE_MAX_DIFF", "0.35") or 0.35)
RULE_MIN_LIQ = float(env("RULE_MIN_LIQ", "1000") or 1000)
RULE_LIQ_MIN = float(env("RULE_LIQ_MIN", "2000") or 2000)
RULE_MAX_SPREAD = float(env("RULE_MAX_SPREAD", "0.03") or 0.03)
RULE_MIN_DEPTH = float(env("RULE_MIN_DEPTH", "10") or 10)
