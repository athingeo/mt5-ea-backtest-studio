"""Διαβάζει την αναφορά HTML του MT5 Strategy Tester.

Οι ετικέτες της περίληψης γράφονται στη γλώσσα του MT5. Υποστηρίζονται αγγλικά και ελληνικά.
Στον πίνακα συναλλαγών οι λέξεις buy, sell, in, out είναι αγγλικές (επιβεβαιώθηκε σε ελληνικό MT5)."""
import re
import unicodedata
from datetime import datetime
from html.parser import HTMLParser

from .mt5 import read_text_any

def fold(text):
    """Πεζά και χωρίς τόνους, για σύγκριση ετικετών."""
    t = unicodedata.normalize("NFD", str(text).lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn").strip()


# Κανονικό όνομα: [ονόματα στην αναφορά]. Όλα χωρίς τόνους.
ALIASES = {
    "expert": ["expert", "ειδικος συμβουλος"],
    "symbol": ["symbol", "συμβολο"],
    "period": ["period", "περιοδος"],
    "initial deposit": ["initial deposit", "αρχικη καταθεση"],
    "history quality": ["history quality", "ποιοτητα ιστορικων δεδομενων"],
    "total net profit": ["total net profit", "συνολικο μικτο κερδος"],
    "balance drawdown absolute": ["balance drawdown absolute", "απολυτη μειωση υπολοιπου"],
    "equity drawdown absolute": ["equity drawdown absolute", "απολυτη μειωση καθαρης αξιας"],
    "balance drawdown maximal": ["balance drawdown maximal", "μεγιστη πτωση υπολοιπου"],
    "equity drawdown maximal": ["equity drawdown maximal", "μεγιστη πτωση καθαρης αξιας"],
    "profit factor": ["profit factor", "συντελεστης κεδους", "συντελεστης κερδους"],
    "total trades": ["total trades", "συνολο συναλλαγων"],
    "gross profit": ["gross profit", "μικτο κερδος"],
    "gross loss": ["gross loss", "μικτες απωλειες"],
    "profit trades": ["profit trades (% of total)", "συναλλαγες με κερδος (% του συνολου)"],
    "min hold": ["minimal position holding time", "min position holding time", "minimum position holding time",
                 "ελαχιστος χρονος κρατησης θεσης"],
}
_REVERSE = {fold(a): canon for canon, names in ALIASES.items() for a in names}


def parse_duration(text):
    """'108:55:00' -> δευτερόλεπτα."""
    m = re.match(r"^\s*(\d+):(\d{1,2}):(\d{1,2})\s*$", str(text or ""))
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) if m else None


def percent_in(text):
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*%", str(text or ""))
    return float(m.group(1).replace(",", ".")) if m else None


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
                key = fold(c[:-1])
                key = _REVERSE.get(key, key)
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
