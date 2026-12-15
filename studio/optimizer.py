"""Optimizer: ανάγνωση .set με εύρη, ανάγνωση αποτελεσμάτων optimization (XML του MT5), κατάταξη, δημιουργία .set για τους υποψήφιους."""
import re
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path

from .mt5 import read_text_any

# Σειρά στηλών του πίνακα optimization του MT5: Pass, Result, Profit, Expected Payoff, Profit Factor,
# Recovery Factor, Sharpe Ratio, Custom, Equity DD %, Trades, και μετά οι παράμετροι.
STD_COLS = ["pass", "result", "profit", "payoff", "pf", "recovery", "sharpe", "custom", "dd_pct", "trades"]
# Τιμές OptimizationCriterion στο αρχείο ρυθμίσεων του MT5 tester.
CRITERION_BALANCE_MAX = 0
CRITERION_RECOVERY = 4
DD_FACTOR = 2.0     # φίλτρο κατάταξης NLF: drawdown από την κορυφή έως 2 φορές το όριο (το static όριο μετριέται από το αρχικό κεφάλαιο)


class EmptyResults(ValueError):
    """Το XML έχει μόνο επικεφαλίδες. Το MT5 το γράφει έτσι όταν το optimization ξεκινά από γραμμή εντολών."""


def _to_float(text):
    if text is None:
        return None
    t = str(text).replace(" ", "").replace(" ", "").strip()
    if not t:
        return None
    if "," in t and "." not in t:
        t = t.replace(",", ".")
    else:
        t = t.replace(",", "")
    try:
        return float(t)
    except ValueError:
        return None


# ---------- .set αρχείο ----------
def parse_set_ranges(path):
    """Επιστρέφει λίστα με dict: name, value, start, step, stop, optimize. Διαβάζει UTF-16 ή UTF-8."""
    out = []
    for line in read_text_any(path).splitlines():
        line = line.strip().lstrip("﻿")
        if not line or line.startswith(";") or "=" not in line:
            continue
        name, rest = line.split("=", 1)
        parts = rest.split("||")
        item = {"name": name.strip(), "value": parts[0].strip(), "start": None, "step": None, "stop": None, "optimize": False}
        if len(parts) >= 5:
            item["start"], item["step"], item["stop"] = (parts[1].strip(), parts[2].strip(), parts[3].strip())
            item["optimize"] = parts[4].strip().upper() == "Y"
        out.append(item)
    return out


def count_combinations(ranges):
    """Πόσοι συνδυασμοί προκύπτουν από τις παραμέτρους με optimize=Y. None αν δεν υπολογίζεται."""
    total = 1
    n = 0
    for r in ranges:
        if not r["optimize"]:
            continue
        a, st, b = _to_float(r["start"]), _to_float(r["step"]), _to_float(r["stop"])
        if a is None or st in (None, 0) or b is None:
            return None
        total *= max(1, int(round((b - a) / st)) + 1)
        n += 1
    return total if n else 0


def build_candidate_set(base_set_path, params, out_path, note=""):
    """Γράφει .set με σταθερές τιμές: οι παράμετροι του optimization παίρνουν τις τιμές του υποψηφίου.
    Οι υπόλοιπες γραμμές κρατούν την αρχική τιμή τους."""
    lines = []
    for raw in read_text_any(base_set_path).splitlines():
        line = raw.strip().lstrip("﻿")
        if not line or line.startswith(";") or "=" not in line:
            if line:
                lines.append(line)
            continue
        name, rest = line.split("=", 1)
        name = name.strip()
        value = params.get(name, rest.split("||")[0].strip())
        lines.append(f"{name}={value}")
    head = ["; saved by MT5 EA Backtest Studio"] + ([f"; {note}"] if note else [])
    text = "\r\n".join(head + lines) + "\r\n"
    Path(out_path).write_bytes(b"\xff\xfe" + text.encode("utf-16-le"))
    return str(out_path)


# ---------- Αποτελέσματα optimization (XML) ----------
def _local(tag):
    return tag.rsplit("}", 1)[-1]


def read_xml_rows(path):
    """Διαβάζει XML τύπου Excel 2003 (SpreadsheetML). Επιστρέφει λίστα γραμμών, κάθε γραμμή λίστα κειμένων."""
    raw = Path(path).read_bytes()
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        text = read_text_any(path)
        text = re.sub(r"^\s*<\?xml[^>]*\?>", "", text.lstrip("﻿"))
        root = ET.fromstring(text.encode("utf-8"))
    rows = []
    for row in root.iter():
        if _local(row.tag) != "Row":
            continue
        cells = []
        for cell in row:
            if _local(cell.tag) != "Cell":
                continue
            idx = None
            for k, v in cell.attrib.items():
                if _local(k) == "Index":
                    idx = int(v)
            if idx is not None:
                while len(cells) < idx - 1:
                    cells.append("")
            data = next((d for d in cell if _local(d.tag) == "Data"), None)
            cells.append((data.text or "").strip() if data is not None else "")
        rows.append(cells)
    return rows


def _col_index(headers):
    """Οι 10 πρώτες στήλες είναι πάντα οι στάνταρ στήλες του MT5. Αν οι κεφαλίδες τους είναι αγγλικές,
    ελέγχουμε τη σειρά με το όνομα. Αλλιώς (π.χ. ελληνικό MT5) κρατάμε τη γνωστή σειρά."""
    cols = {k: i for i, k in enumerate(STD_COLS)}
    low = [h.lower() for h in headers[:10]]
    found = {}
    for i, h in enumerate(low):
        if h == "pass":
            found["pass"] = i
        elif h == "result":
            found["result"] = i
        elif h == "profit":
            found["profit"] = i
        elif "profit factor" in h:
            found["pf"] = i
        elif "recovery" in h:
            found["recovery"] = i
        elif "trades" in h:
            found["trades"] = i
        elif "payoff" in h:
            found["payoff"] = i
        elif "sharpe" in h:
            found["sharpe"] = i
        elif h == "custom":
            found["custom"] = i
        elif "dd" in h or "drawdown" in h:
            found["dd_pct"] = i
    if all(k in found for k in ("pass", "profit", "pf", "trades", "dd_pct")):
        cols.update(found)
        return cols, "names"
    return cols, "position"


def parse_opt_xml(path):
    """Επιστρέφει (passes, info). Κάθε pass: dict με pass, result, profit, pf, recovery, dd_pct, trades, params (dict)."""
    rows = [r for r in read_xml_rows(path) if any(c for c in r)]
    if len(rows) < 2:
        raise EmptyResults("Το αρχείο δεν έχει αποτελέσματα optimization.")
    headers = rows[0]
    if len(headers) < 11:
        raise ValueError("Το αρχείο δεν μοιάζει με αποτελέσματα optimization του MT5 (λείπουν στήλες).")
    cols, how = _col_index(headers)
    param_idx = list(range(10, len(headers)))
    passes = []
    for r in rows[1:]:
        r = r + [""] * (len(headers) - len(r))
        g = lambda key: _to_float(r[cols[key]]) if key in cols else None
        p = {"pass": int(g("pass") or 0), "result": g("result"), "profit": g("profit"), "pf": g("pf"),
             "recovery": g("recovery"), "sharpe": g("sharpe"), "dd_pct": g("dd_pct"),
             "trades": int(g("trades") or 0),
             "params": {headers[i]: r[i] for i in param_idx if headers[i]}}
        if p["profit"] is None:
            continue
        passes.append(p)
    return passes, {"columns": how, "headers": headers, "count": len(passes)}


def rank_passes(passes, rules, mode="nlf", min_trades=0, top_n=5):
    """mode nlf: φίλτρα (κέρδος>0, profit factor, αριθμός συναλλαγών, drawdown) και κατάταξη με κέρδος ÷ drawdown.
    mode profit: μόνο κέρδος. Επιστρέφει (ranked, info)."""
    total = len(passes)
    if mode == "profit":
        ranked = sorted(passes, key=lambda p: p["profit"], reverse=True)
        return ranked, {"total": total, "kept": total, "mode": mode}
    max_dd = float(rules.get("max_dd_pct", 4.0)) * DD_FACTOR
    min_pf = float(rules.get("min_profit_factor", 1.3))
    kept = []
    for p in passes:
        if p["profit"] is None or p["profit"] <= 0:
            continue
        if p["trades"] < min_trades:
            continue
        if p["pf"] is not None and p["pf"] < min_pf:
            continue
        if p["dd_pct"] is not None and p["dd_pct"] > max_dd:
            continue
        p = dict(p)
        p["score"] = p["profit"] / max(p["dd_pct"] if p["dd_pct"] is not None else 1.0, 0.5)
        kept.append(p)
    kept.sort(key=lambda p: p["score"], reverse=True)
    return kept, {"total": total, "kept": len(kept), "mode": mode, "max_dd": max_dd, "min_pf": min_pf, "min_trades": min_trades}


# ---------- Περίοδοι ----------
def default_split(d_from, d_to):
    """Προτεινόμενη ημερομηνία χωρισμού. Αν υπάρχει αλλαγή έτους, ο έλεγχος ξεκινά την 1η Ιανουαρίου του τελευταίου έτους.
    Αλλιώς κρατά το πρώτο 70% για βελτιστοποίηση."""
    if d_to.year > d_from.year and (d_to - date(d_to.year, 1, 1)).days >= 60:
        return date(d_to.year, 1, 1)
    return d_from + timedelta(days=int((d_to - d_from).days * 0.7))


def split_periods(d_from, d_to, split):
    """Επιστρέφει ((A_από, A_έως), (B_από, B_έως)). Το A τελειώνει την προηγούμενη μέρα από το split."""
    if not (d_from < split <= d_to):
        raise ValueError("Η ημερομηνία χωρισμού πρέπει να είναι μέσα στην περίοδο.")
    return (d_from, split - timedelta(days=1)), (split, d_to)


# ---------- Δημιουργία .set από το .mq5 ----------
NUM_TYPES = {"int", "uint", "long", "ulong", "short", "ushort", "char", "uchar"}
FLOAT_TYPES = {"double", "float"}
_INPUT_RE = re.compile(r"^\s*(?:sinput|input)\s+([A-Za-z_]\w*)\s+([A-Za-z_]\w*)\s*=\s*([^;]+?)\s*;\s*(?://\s*(.*))?$")
_GROUP_RE = re.compile(r'^\s*(?:sinput|input)\s+group\s+"([^"]*)"')
_NUM_LITERAL = re.compile(r"^[+-]?\d+(?:\.\d+)?$")


def parse_mq5_inputs(path):
    """Διαβάζει τα input από πηγαίο κώδικα .mq5. Επιστρέφει λίστα dict:
    name, type, value, comment, group, kind (int, float, bool, string, other), optimizable.
    Παραμέτρους με τιμή που δεν είναι απλός αριθμός, true/false ή κείμενο (enum, παράσταση) τις παραλείπει,
    ώστε το MT5 να χρησιμοποιήσει την προεπιλογή του EA."""
    out = []
    group = ""
    for raw in read_text_any(path).splitlines():
        g = _GROUP_RE.match(raw)
        if g:
            group = g.group(1).strip("= ").strip()
            continue
        m = _INPUT_RE.match(raw)
        if not m:
            continue
        typ, name, val, comment = m.group(1), m.group(2), m.group(3).strip(), (m.group(4) or "").strip()
        kind = None
        if typ in NUM_TYPES and _NUM_LITERAL.match(val):
            kind = "int"
        elif typ in FLOAT_TYPES and _NUM_LITERAL.match(val):
            kind = "float"
        elif typ == "bool" and val in ("true", "false"):
            kind = "bool"
        elif typ == "string" and len(val) >= 2 and val[0] == '"' and val[-1] == '"':
            kind, val = "string", val[1:-1]
        if kind is None:
            continue
        out.append({"name": name, "type": typ, "value": val, "comment": comment, "group": group,
                    "kind": kind, "optimizable": kind in ("int", "float")})
    return out


def _nice_step(raw, integer):
    import math
    if raw <= 0:
        return 1.0 if integer else 0.1
    mag = 10 ** math.floor(math.log10(raw))
    best = min((m * mag for m in (1, 2, 2.5, 5, 10)), key=lambda s: abs(s - raw))
    if integer:
        best = max(1, round(best))
    return best


def suggest_range(item, spread=0.3, points=5):
    """Προτείνει (από, βήμα, έως) γύρω από την τιμή, με στρογγυλά βήματα. Ακέραιοι: βήμα τουλάχιστον 1."""
    v = float(item["value"])
    integer = item["kind"] == "int"
    if v == 0:
        lo, hi = (0.0, 4.0) if integer else (0.0, 1.0)
    else:
        lo, hi = sorted((v * (1 - spread), v * (1 + spread)))
    step = _nice_step((hi - lo) / (points - 1), integer)
    if v == 0:
        lo = 0.0
    else:
        lo = round((v - step * (points - 1) / 2) / step) * step     # η τιμή του EA μένει στη μέση
        if v > 0 and lo < 0:
            lo = 0.0
    hi = lo + step * (points - 1)
    if integer:
        return str(int(lo)), str(int(step)), str(int(hi))
    return f"{round(lo, 4):g}", f"{step:g}", f"{round(hi, 4):g}"


def write_set(path, rows, note=""):
    """rows: λίστα dict με name, value, optimize (bool), start, step, stop. Γράφει .set UTF-16 όπως το MT5."""
    lines = ["; saved by MT5 EA Backtest Studio"] + ([f"; {note}"] if note else [])
    for r in rows:
        if r.get("optimize"):
            lines.append(f"{r['name']}={r['value']}||{r['start']}||{r['step']}||{r['stop']}||Y")
        else:
            lines.append(f"{r['name']}={r['value']}")
    text = "\r\n".join(lines) + "\r\n"
    Path(path).write_bytes(b"\xff\xfe" + text.encode("utf-16-le"))
    return str(path)
