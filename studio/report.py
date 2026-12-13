"""Διαβάζει την αναφορά HTML του MT5 Strategy Tester.

Σημαντικό: η αναφορά MT5 γράφεται στη γλώσσα του terminal. Ο αναγνώστης περιμένει ΑΓΓΛΙΚΑ
(buy, sell, in, out). Αν το MT5 είναι σε άλλη γλώσσα, άλλαξέ το σε English."""
import re
from datetime import datetime
from html.parser import HTMLParser

from .mt5 import read_text_any

DT_RE = re.compile(r"^\d{4}\.\d{2}\.\d{2} \d{2}:\d{2}(:\d{2})?$")


class _Rows(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self._row = None
        self._cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th"):
            if self._row is None:
                self._row = []
            self._cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            if self._row is not None:
                self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr":
            if self._row:
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def num(text):
    """'1 234.50' -> 1234.5 . Επιστρέφει None αν δεν είναι αριθμός."""
    if text is None:
        return None
    s = str(text).replace("\xa0", "").replace(" ", "").replace("%", "")
    if not s:
        return None
    if "," in s and "." not in s:
        s = s.replace(",", ".")
    else:
        s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def first_number(text):
    """Πρώτος αριθμός μιας τιμής όπως '1 500.00 (3.00%)'."""
    if text is None:
        return None
    head = str(text).split("(")[0]
    return num(head)


def paren_pct(text):
    m = re.search(r"\(([-\d.,\s]+)%\)", str(text or ""))
    return num(m.group(1)) if m else None


def _dt(s):
    for fmt in ("%Y.%m.%d %H:%M:%S", "%Y.%m.%d %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


def parse_report(path):
    text = read_text_any(path)
    p = _Rows()
    p.feed(text)
    rows = p.rows

    summary = {}
    for cells in rows:
        for i, c in enumerate(cells[:-1]):
            if c.endswith(":") and len(c) > 2:
                key = c[:-1].strip().lower()
                if key not in summary:
                    summary[key] = cells[i + 1]

    deals = []
    for cells in rows:
        if len(cells) >= 12 and DT_RE.match(cells[0]) and cells[1].isdigit() and num(cells[11]) is not None:
            t = _dt(cells[0])
            if t is None:
                continue
            deals.append({
                "time": t,
                "deal": cells[1],
                "symbol": cells[2],
                "type": cells[3].lower(),
                "direction": cells[4].lower(),
                "volume": num(cells[5]) or 0.0,
                "price": num(cells[6]) or 0.0,
                "commission": num(cells[8]) or 0.0,
                "swap": num(cells[9]) or 0.0,
                "profit": num(cells[10]) or 0.0,
                "balance": num(cells[11]) or 0.0,
            })

    initial = first_number(summary.get("initial deposit"))
    if initial is None:
        for d in deals:
            if d["type"] == "balance" and d["profit"] > 0:
                initial = d["profit"]
                break

    return {
        "summary": summary,
        "deals": deals,
        "trades": build_trades(deals),
        "initial_deposit": initial,
        "meta": {k: summary.get(k, "") for k in ("expert", "symbol", "period", "history quality")},
    }


def build_trades(deals):
    """Ενώνει τις συναλλαγές 'in' και 'out' ανά σύμβολο (σειρά FIFO). Η διάρκεια είναι προσέγγιση."""
    open_q = {}
    trades = []
    for d in deals:
        if d["type"] not in ("buy", "sell"):
            continue
        direction = d["direction"]
        if direction == "in":
            open_q.setdefault(d["symbol"], []).append(
                {"time": d["time"], "type": d["type"], "volume": d["volume"], "comm": d["commission"]})
        elif direction in ("out", "in/out", "inout", "out by"):
            q = open_q.get(d["symbol"], [])
            if not q:
                continue
            entry = q[0]
            comm = d["commission"]
            if d["volume"] and entry["volume"] > d["volume"] + 1e-9:
                share = d["volume"] / entry["volume"]
                comm += entry["comm"] * share
                entry["comm"] -= entry["comm"] * share
                entry["volume"] -= d["volume"]
                open_time = entry["time"]
                trade_type = entry["type"]
            else:
                comm += entry["comm"]
                open_time = entry["time"]
                trade_type = entry["type"]
                q.pop(0)
            net = d["profit"] + d["swap"] + comm
            trades.append({
                "open": open_time, "close": d["time"], "symbol": d["symbol"], "type": trade_type,
                "volume": d["volume"], "net": net,
                "hold_sec": max(0.0, (d["time"] - open_time).total_seconds()),
            })
    trades.sort(key=lambda t: t["close"])
    return trades
