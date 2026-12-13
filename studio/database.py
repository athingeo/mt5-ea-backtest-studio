import sqlite3
from .config import DB_FILE

COLUMNS = [
    ("created_at", "TEXT NOT NULL DEFAULT ''"),
    ("terminal_name", "TEXT NOT NULL DEFAULT ''"),
    ("terminal_path", "TEXT NOT NULL DEFAULT ''"),
    ("ea_name", "TEXT NOT NULL DEFAULT ''"),
    ("symbol", "TEXT NOT NULL DEFAULT ''"),
    ("timeframe", "TEXT NOT NULL DEFAULT ''"),
    ("date_from", "TEXT NOT NULL DEFAULT ''"),
    ("date_to", "TEXT NOT NULL DEFAULT ''"),
    ("status", "TEXT NOT NULL DEFAULT ''"),
    ("ini_path", "TEXT NOT NULL DEFAULT ''"),
    ("report_path", "TEXT NOT NULL DEFAULT ''"),
    ("log", "TEXT DEFAULT ''"),
    ("verdict", "TEXT DEFAULT ''"),
    ("metrics_json", "TEXT DEFAULT ''"),
]


def _con():
    return sqlite3.connect(DB_FILE)


def init_db():
    with _con() as con:
        con.execute("CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY AUTOINCREMENT)")
        have = {r[1] for r in con.execute("PRAGMA table_info(runs)").fetchall()}
        for name, decl in COLUMNS:
            if name not in have:
                con.execute(f"ALTER TABLE runs ADD COLUMN {name} {decl}")


def add_run(values):
    """values: dict με κλειδιά από COLUMNS."""
    names = [c for c, _ in COLUMNS if c in values]
    with _con() as con:
        cur = con.execute(
            f"INSERT INTO runs({','.join(names)}) VALUES({','.join('?' for _ in names)})",
            [values[n] for n in names])
        return cur.lastrowid


def update_run(run_id, **fields):
    if not fields:
        return
    sets = ",".join(f"{k}=?" for k in fields)
    with _con() as con:
        con.execute(f"UPDATE runs SET {sets} WHERE id=?", [*fields.values(), run_id])


def list_runs(limit=500):
    with _con() as con:
        con.row_factory = sqlite3.Row
        return [dict(r) for r in con.execute(
            "SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]


def delete_run(run_id):
    with _con() as con:
        con.execute("DELETE FROM runs WHERE id=?", (run_id,))


def get_run(run_id):
    with _con() as con:
        con.row_factory = sqlite3.Row
        r = con.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return dict(r) if r else None
