from pathlib import Path
import json
import os

APP_NAME = "MT5_EA_Backtest_Studio"
_local = os.environ.get("LOCALAPPDATA")
APP_DIR = (Path(_local) if _local else Path.home() / "AppData" / "Local") / APP_NAME
APP_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_FILE = APP_DIR / "config.json"
DB_FILE = APP_DIR / "history.sqlite3"
JOBS_DIR = APP_DIR / "jobs"
JOBS_DIR.mkdir(parents=True, exist_ok=True)

# Προεπιλεγμένοι κανόνες: NLF 50K Instant Flex, όπως τους ξέρουμε στις 2026-12-09.
# Οι κανόνες αλλάζουν. Έλεγξέ τους στο FAQ της NLF και διόρθωσέ τους στην καρτέλα Κανόνες.
DEFAULT_RULES = {
    "name": "NLF 50K Instant Flex",
    "start_balance": 50000.0,
    "daily_dd_pct": 3.0,
    "max_dd_pct": 4.0,
    "max_dd_mode": "static",       # unknown, static, trailing. Η σελίδα της NLF (Instant Flex) γράφει «4% (Static)» για το Max Drawdown (screenshot χρήστη, 2026-12-15).
    "risk_per_trade_pct": 1.0,
    "min_hold_sec": 120,
    "best_day_max_pct": 15.0,
    "qualifying_win_pct": 0.5,
    "qualifying_wins_needed": 10,
    "min_profit_factor": 1.30,
    "min_trades": 200,
    "min_history_quality": 90,
    "stress_contract_size": 100,   # ουγγιές ανά lot (χρυσός)
}

DEFAULT_SETTINGS = {
    "symbol": "XAUUSD",
    "timeframe": "M5",
    "date_from": "2025-01-01",
    "date_to": "",
    "deposit": 50000.0,
    "currency": "USD",
    "leverage": "100",
    "model": "4",
}


def load_config():
    cfg = {}
    if CONFIG_FILE.exists():
        try:
            cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
    cfg.setdefault("terminals", [])
    cfg.setdefault("selected_terminal", "")
    cfg.setdefault("ea_style", 0)
    rules = dict(DEFAULT_RULES)
    rules.update(cfg.get("rules", {}))
    if cfg.get("rules_schema", 0) < 2:
        rules["max_dd_mode"] = "static"     # μετανάστευση: η σελίδα της NLF γράφει Static για το Max Drawdown
        cfg["rules_schema"] = 2
    cfg["rules"] = rules
    settings = dict(DEFAULT_SETTINGS)
    settings.update(cfg.get("settings", {}))
    cfg["settings"] = settings
    return cfg


def save_config(data):
    CONFIG_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
