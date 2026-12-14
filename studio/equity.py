"""Ανάγνωση του αρχείου equity που εξάγει το MT5 από το tab Γράφημα του tester
(στήλες DATE, BALANCE, EQUITY, DEPOSIT LOAD) και μέτρηση πτώσεων μέσα στη μέρα.

Γιατί χρειάζεται: η κανονική αναφορά MT5 δεν έχει equity ανά μέρα. Αυτό το αρχείο έχει.
Όριο: το αρχείο έχει σημεία μόνο όταν αλλάζει κάτι, όχι σε κάθε tick. Οι πτώσεις μέσα στη μέρα
που μετράμε είναι προσεγγίσεις και μπορεί να είναι λίγο μικρότερες από τις πραγματικές."""
from datetime import datetime
from pathlib import Path

_FORMATS = ("%Y.%m.%d %H:%M:%S", "%Y.%m.%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
            "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M")


def read_text(path):
    """Διαβάζει το αρχείο σε κάθε γνωστή κωδικοποίηση. Δουλεύει και όταν τα πρώτα byte (BOM) έχουν χαλάσει."""
    data = Path(path).read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="ignore")
    if data[:3] == b"\xef\xbb\xbf":
        return data[3:].decode("utf-8", errors="ignore")
    # Χαλασμένο BOM: το FF FE έγινε δύο χαρακτήρες αντικατάστασης (EF BF BD EF BF BD).
    if data[:6] == b"\xef\xbf\xbd\xef\xbf\xbd":
        return data[6:].decode("utf-16-le", errors="ignore")
    if b"\x00" in data[:200]:
        return data.decode("utf-16-le", errors="ignore").lstrip("﻿�")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="ignore")


def _to_dt(s):
    s = s.strip()
    for f in _FORMATS:
        try:
            return datetime.strptime(s, f)
        except ValueError:
            continue
    return None


def _num(s):
    try:
        return float(s.strip().replace(" ", "").replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def is_equity_csv(path):
    try:
        head = read_text(path)[:600].lower()
    except Exception:
        return False
    return "balance" in head and "equity" in head and "date" in head


def parse_equity_csv(path):
    """Επιστρέφει λίστα (ώρα, balance, equity). Σηκώνει ValueError αν το αρχείο δεν είναι σωστό."""
    text = read_text(path)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 3:
        raise ValueError("Το αρχείο equity είναι σχεδόν άδειο.")
    header = lines[0].lower()
    if "balance" not in header or "equity" not in header:
        raise ValueError("Το αρχείο δεν μοιάζει με εξαγωγή γραφήματος του MT5 (λείπουν οι στήλες BALANCE και EQUITY). "
                         "Χρειάζεται το αρχείο που βγαίνει από το tab Γράφημα του tester.")
    delim = "\t" if "\t" in lines[0] else (";" if ";" in lines[0] else ",")
    cols = [c.strip().strip("<>\"").lower().lstrip("﻿�") for c in lines[0].split(delim)]
    try:
        i_date = next(i for i, c in enumerate(cols) if c.endswith("date") or c == "time")
        i_bal = cols.index("balance")
        i_eq = cols.index("equity")
    except (StopIteration, ValueError):
        raise ValueError("Δεν βρέθηκαν οι στήλες DATE, BALANCE και EQUITY στο αρχείο.")
    pts = []
    for ln in lines[1:]:
        parts = ln.split(delim)
        if len(parts) <= max(i_date, i_bal, i_eq):
            continue
        t = _to_dt(parts[i_date])
        b, e = _num(parts[i_bal]), _num(parts[i_eq])
        if t is None or b is None or e is None:
            continue
        pts.append((t, b, e))
    if len(pts) < 2:
        raise ValueError("Δεν διάβασα έγκυρες γραμμές από το αρχείο equity.")
    pts.sort(key=lambda p: p[0])
    return pts


def analyze_equity(points, rules, start=None):
    """Μετράει από το equity: (1) τη χειρότερη πτώση μέσα στη μέρα από το υψηλό της ημέρας,
    (2) τη χειρότερη πτώση από την κορυφή όλου του τεστ, (3) πόσο κάτω από το αρχικό κεφάλαιο έφτασε.

    Μέρα που ξεπερνά το όριο θεωρείται ΣΙΓΟΥΡΗ όταν το υψηλό και η χαμηλή τιμή έγιναν την ίδια ημερομηνία.
    Αν το υψηλό ήρθε από την προηγούμενη μέρα (π.χ. Παρασκευή και μετά Δευτέρα), το αρχείο δεν δείχνει το equity
    στη στιγμή της αλλαγής ημέρας, άρα η μέρα θεωρείται ΑΒΕΒΑΙΗ."""
    start = start or points[0][1] or rules["start_balance"]
    daily_limit = start * rules["daily_dd_pct"] / 100

    peak = points[0][2]
    max_dd = 0.0
    max_dd_day = None
    min_eq = points[0][2]

    cur_day = None
    day_high, day_high_t = points[0][2], points[0][0]
    prev_eq, prev_t = points[0][2], points[0][0]
    days = {}      # ημερομηνία -> (πτώση, υψηλό, χαμηλό, ώρα υψηλού, ώρα χαμηλού)
    for t, b, e in points:
        d = t.date()
        if d != cur_day:
            cur_day = d
            day_high, day_high_t = prev_eq, prev_t     # το τελευταίο γνωστό equity πριν τη νέα μέρα
        if e > day_high:
            day_high, day_high_t = e, t
        drop = day_high - e
        if d not in days or drop > days[d][0]:
            days[d] = (drop, day_high, e, day_high_t, t)
        if e > peak:
            peak = e
        dd = peak - e
        if dd > max_dd:
            max_dd, max_dd_day = dd, d
        if e < min_eq:
            min_eq = e
        prev_eq, prev_t = e, t

    over = []
    for d, (drop, hi, lo, th, tl) in days.items():
        if drop >= daily_limit:
            over.append({"date": str(d), "drop": round(drop, 2), "pct": round(drop / start * 100, 2),
                         "high": round(hi, 2), "low": round(lo, 2),
                         "high_time": th.strftime("%Y-%m-%d %H:%M"), "low_time": tl.strftime("%Y-%m-%d %H:%M"),
                         "certain": th.date() == tl.date()})
    over.sort(key=lambda x: -x["drop"])
    worst_day = max(days, key=lambda k: days[k][0])
    worst = days[worst_day]
    ndays = len(days)
    return {
        "points": len(points),
        "days": ndays,
        "points_per_day": round(len(points) / ndays, 1) if ndays else 0,
        "first": points[0][0].strftime("%Y-%m-%d"),
        "last": points[-1][0].strftime("%Y-%m-%d"),
        "start_balance": round(points[0][1], 2),
        "end_balance": round(points[-1][1], 2),
        "start_equity": round(points[0][2], 2),
        "worst_intraday_drop": round(worst[0], 2),
        "worst_intraday_drop_pct": round(worst[0] / start * 100, 2),
        "worst_intraday_day": str(worst_day),
        "over_days": over[:8],
        "days_over_daily_limit": len(over),
        "days_over_certain": sum(1 for x in over if x["certain"]),
        "days_over_uncertain": sum(1 for x in over if not x["certain"]),
        "days_over_70pct": sum(1 for v in days.values() if v[0] >= 0.7 * daily_limit),
        "peak_drawdown": round(max_dd, 2),
        "peak_drawdown_pct": round(max_dd / start * 100, 2),
        "peak_drawdown_day": str(max_dd_day) if max_dd_day else "",
        "drawdown_from_start": round(max(0.0, start - min_eq), 2),
        "min_equity": round(min_eq, 2),
        "daily_limit": round(daily_limit, 2),
    }
