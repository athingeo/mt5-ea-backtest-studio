"""Υπολογισμός αριθμών και έλεγχος κανόνων Prop Firm από μια αναφορά MT5.

Όριο που πρέπει να ξέρεις: η αναφορά MT5 δεν έχει το equity (κέρδος με τις ανοιχτές θέσεις) μέρα με τη μέρα.
Η αναφορά δίνει μόνο το συνολικό μέγιστο equity drawdown. Οι έλεγχοι ημερήσιου και συνολικού drawdown
το χρησιμοποιούν όπου γίνεται και δηλώνουν ΑΒΕΒΑΙΟ όπου δεν γίνεται."""
import math
import statistics
from collections import defaultdict

from .report import first_number, paren_pct, parse_duration, percent_in


def _round(x, n=2):
    return None if x is None else round(float(x), n)


def analyze(parsed, rules):
    trades = parsed["trades"]
    deals = parsed["deals"]
    summ = parsed["summary"]
    if not trades:
        return {"error": "Δεν βρέθηκαν συναλλαγές στην αναφορά. Είτε το EA δεν έκανε καμία συναλλαγή είτε η αναφορά είναι σε γλώσσα "
                         "που δεν υποστηρίζεται ακόμα (υποστηρίζονται αγγλικά και ελληνικά). Στείλε μου την αναφορά."}

    start = parsed.get("initial_deposit") or rules["start_balance"]
    nets = [t["net"] for t in trades]
    n = len(nets)
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x < 0]
    gross_win = sum(wins)
    gross_loss = -sum(losses)
    net_profit = sum(nets)
    pf = (gross_win / gross_loss) if gross_loss > 0 else None

    # Καμπύλη balance από τις συναλλαγές της αναφοράς.
    peak = start
    max_dd_abs = 0.0
    max_dd_pct = 0.0
    min_balance = start
    for d in deals:
        b = d["balance"]
        if b <= 0:
            continue
        peak = max(peak, b)
        min_balance = min(min_balance, b)
        dd = peak - b
        if dd > max_dd_abs:
            max_dd_abs = dd
            max_dd_pct = dd / peak * 100 if peak else 0.0

    # Balance στην αρχή κάθε μέρας.
    sod = {}
    prev = 0.0
    for d in deals:
        day = d["time"].date()
        if day not in sod:
            sod[day] = prev if prev > 0 else start
        prev = d["balance"]

    day_net = defaultdict(float)
    month_net = defaultdict(float)
    year_net = defaultdict(float)
    for t in trades:
        c = t["close"]
        day_net[c.date()] += t["net"]
        month_net[c.strftime("%Y-%m")] += t["net"]
        year_net[c.year] += t["net"]

    worst_day, worst_day_loss = None, 0.0
    for day, v in day_net.items():
        if v < worst_day_loss:
            worst_day, worst_day_loss = day, v
    worst_day_loss_pct = (-worst_day_loss / sod.get(worst_day, start) * 100) if worst_day else 0.0
    best_day_val = max(day_net.values()) if day_net else 0.0
    best_day_share = (best_day_val / net_profit * 100) if net_profit > 0 else None

    streak = cur = 0
    for x in nets:
        cur = cur + 1 if x < 0 else 0
        streak = max(streak, cur)

    tstat = None
    if n >= 2:
        sd = statistics.pstdev(nets)
        if sd > 0:
            tstat = statistics.mean(nets) / sd * math.sqrt(n)

    min_hold = rules["min_hold_sec"]
    short_trades = sum(1 for t in trades if t["hold_sec"] < min_hold)
    q_amount = start * rules["qualifying_win_pct"] / 100
    q_wins = sum(1 for x in nets if x >= q_amount)
    worst_trade = min(nets)
    worst_trade_pct = -worst_trade / start * 100 if worst_trade < 0 else 0.0

    rep_equity_dd = first_number(summ.get("equity drawdown maximal"))
    rep_equity_dd_pct = paren_pct(summ.get("equity drawdown maximal"))
    rep_balance_dd = first_number(summ.get("balance drawdown maximal"))
    # Το MT5 υπολογίζει profit factor και ποσοστό επιτυχίας με δικό του τρόπο. Τα δείχνουμε όπως τα δείχνει η αναφορά.
    gp, gl = first_number(summ.get("gross profit")), first_number(summ.get("gross loss"))
    if gp is not None and gl:
        pf = gp / abs(gl)
    rep_win_rate = paren_pct(summ.get("profit trades"))
    rep_equity_abs = first_number(summ.get("equity drawdown absolute"))
    rep_min_hold = parse_duration(summ.get("min hold"))
    quality = percent_in(summ.get("history quality"))
    commission_total = sum(d["commission"] for d in deals if d["type"] in ("buy", "sell"))
    swap_total = sum(d["swap"] for d in deals if d["type"] in ("buy", "sell"))
    gross_before_costs = net_profit - commission_total - swap_total

    buys = sum(1 for t in trades if t["type"] == "buy")
    sells = sum(1 for t in trades if t["type"] == "sell")

    m = {
        "start_balance": _round(start),
        "net_profit": _round(net_profit),
        "net_profit_pct": _round(net_profit / start * 100),
        "profit_factor": _round(pf),
        "profit_factor_raw": round(pf, 4) if pf is not None else None,
        "trades": n,
        "win_rate": _round(rep_win_rate if rep_win_rate is not None else len(wins) / n * 100, 1),
        "avg_win": _round(statistics.mean(wins)) if wins else 0,
        "avg_loss": _round(statistics.mean(losses)) if losses else 0,
        "expected_payoff": _round(net_profit / n),
        "longest_losing_streak": streak,
        "t_stat": _round(tstat),
        "balance_dd_abs": _round(max_dd_abs),
        "balance_dd_pct": _round(max_dd_pct),
        "report_equity_dd_abs": _round(rep_equity_dd),
        "report_equity_dd_pct": _round(rep_equity_dd_pct),
        "report_balance_dd_abs": _round(rep_balance_dd),
        "report_equity_dd_from_start": _round(rep_equity_abs),
        "report_min_hold_sec": rep_min_hold,
        "history_quality_pct": quality,
        "commission_total": _round(commission_total),
        "swap_total": _round(swap_total),
        "gross_before_costs": _round(gross_before_costs),
        "min_balance": _round(min_balance),
        "worst_day": str(worst_day) if worst_day else "",
        "worst_day_loss": _round(worst_day_loss),
        "worst_day_loss_pct": _round(worst_day_loss_pct),
        "best_day_share_pct": _round(best_day_share, 1),
        "worst_trade": _round(worst_trade),
        "worst_trade_pct": _round(worst_trade_pct),
        "short_trades": short_trades,
        "qualifying_wins": q_wins,
        "qualifying_amount": _round(q_amount),
        "buys": buys,
        "sells": sells,
        "months": {k: _round(v) for k, v in sorted(month_net.items())},
        "years": {str(k): _round(v) for k, v in sorted(year_net.items())},
        "first_trade": trades[0]["open"].strftime("%Y-%m-%d"),
        "last_trade": trades[-1]["close"].strftime("%Y-%m-%d"),
        "history_quality": parsed["meta"].get("history quality", ""),
    }
    m["checks"], m["verdict"] = evaluate(m, rules)
    return m


def evaluate(m, rules):
    checks = []

    def add(name, status, text):
        checks.append({"name": name, "status": status, "text": text})

    start = m["start_balance"]
    daily_limit = start * rules["daily_dd_pct"] / 100
    max_limit = start * rules["max_dd_pct"] / 100
    eq_dd = m["report_equity_dd_abs"]

    # 1. Ελάχιστη διάρκεια συναλλαγής
    rmh = m.get("report_min_hold_sec")
    if rmh is not None and rmh >= rules["min_hold_sec"] and m["short_trades"] == 0:
        add("Ελάχιστη διάρκεια συναλλαγής", "PASS",
            f"Η μικρότερη διάρκεια θέσης στην αναφορά είναι {rmh // 3600}:{rmh % 3600 // 60:02d}:{rmh % 60:02d}. "
            f"Το όριο είναι {rules['min_hold_sec']} δευτερόλεπτα.")
    elif m["short_trades"] == 0:
        add("Ελάχιστη διάρκεια συναλλαγής", "PASS", f"Καμία συναλλαγή κάτω από {rules['min_hold_sec']} δευτερόλεπτα.")
    else:
        add("Ελάχιστη διάρκεια συναλλαγής", "FAIL",
            f"{m['short_trades']} συναλλαγές κράτησαν λιγότερο από {rules['min_hold_sec']} δευτερόλεπτα. "
            "Αυτό παραβιάζει τον κανόνα, ακόμα κι αν έκλεισε το stop loss. (Η διάρκεια υπολογίζεται προσεγγιστικά.)")

    # 2. Ημερήσιο όριο
    if m["worst_day_loss"] is not None and -m["worst_day_loss"] > daily_limit:
        add("Ημερήσιο όριο ζημιάς", "FAIL",
            f"Η χειρότερη μέρα ({m['worst_day']}) έχασε {-m['worst_day_loss']:.2f} ({m['worst_day_loss_pct']:.2f}%) "
            f"από κλεισμένες συναλλαγές. Το όριο είναι {daily_limit:.2f} ({rules['daily_dd_pct']}%).")
    elif eq_dd is not None and eq_dd <= daily_limit:
        add("Ημερήσιο όριο ζημιάς", "PASS",
            f"Το μέγιστο equity drawdown όλου του τεστ ({eq_dd:.2f}) είναι κάτω από το ημερήσιο όριο ({daily_limit:.2f}). "
            "Άρα καμία μέρα δεν μπορεί να το ξεπέρασε.")
    elif eq_dd is None:
        add("Ημερήσιο όριο ζημιάς", "WARN",
            f"Η χειρότερη μέρα με κλεισμένες συναλλαγές έχασε {-m['worst_day_loss']:.2f}. Η αναφορά δεν έχει equity, "
            "οπότε δεν ξέρω αν ανοιχτές θέσεις πέρασαν το όριο μέσα στη μέρα.")
    else:
        add("Ημερήσιο όριο ζημιάς", "WARN",
            f"Το μέγιστο equity drawdown ({eq_dd:.2f}) ξεπερνά το ημερήσιο όριο ({daily_limit:.2f}). "
            "Δεν μπορώ να ξέρω αν έγινε μέσα στην ίδια μέρα. ΑΒΕΒΑΙΟ: χρειάζεται έλεγχος με δεδομένα equity.")

    # 3. Συνολικό όριο
    trailing_dd = eq_dd if eq_dd is not None else m["balance_dd_abs"]
    floor = start - max_limit
    mode = rules["max_dd_mode"]
    eq_start = m.get("report_equity_dd_from_start")
    if eq_start is not None:
        static_ok = eq_start <= max_limit
        static_text = f"Το equity δεν έπεσε ποτέ περισσότερο από {eq_start:.2f} κάτω από το αρχικό κεφάλαιο (όριο {max_limit:.2f})."
    else:
        static_ok = m["min_balance"] >= floor
        static_text = f"Το balance έφτασε το πολύ στο {m['min_balance']:.2f} (στατικό όριο {floor:.2f}). Το equity δεν είναι γνωστό."
    trail_text = f"Από την κορυφή το μέγιστο drawdown ήταν {trailing_dd:.2f} (όριο {max_limit:.2f})."
    if trailing_dd <= max_limit:
        add("Συνολικό όριο ζημιάς", "PASS",
            f"Το μέγιστο drawdown ({trailing_dd:.2f}) είναι κάτω από το όριο ({max_limit:.2f}). Ισχύει είτε static είτε trailing.")
    elif not static_ok:
        add("Συνολικό όριο ζημιάς", "FAIL", f"Παραβιάζει ακόμα και το static όριο. {static_text}")
    elif mode == "trailing":
        add("Συνολικό όριο ζημιάς", "FAIL", f"Με trailing όριο παραβιάζεται. {trail_text}")
    elif mode == "static":
        add("Συνολικό όριο ζημιάς", "PASS", f"Με static όριο περνά. {static_text} (Με trailing όριο θα παραβιαζόταν: {trail_text})")
    else:
        add("Συνολικό όριο ζημιάς", "WARN",
            f"Με static όριο περνά: {static_text} Με trailing όριο (ακολουθεί την κορυφή) παραβιάζεται: {trail_text} "
            "Η NLF έχει αντικρουόμενες πληροφορίες: ρώτα την υποστήριξη ποιο ισχύει.")

    # 4. Κίνδυνος ανά trade
    if m["worst_trade_pct"] > rules["risk_per_trade_pct"]:
        add("Κίνδυνος ανά trade", "WARN",
            f"Η μεγαλύτερη ζημιά ενός trade ήταν {m['worst_trade_pct']:.2f}% του κεφαλαίου. Το όριο είναι {rules['risk_per_trade_pct']}%. "
            "Δείχνει την πραγματική ζημιά και όχι το ρίσκο στο stop loss.")
    else:
        add("Κίνδυνος ανά trade", "PASS",
            f"Η μεγαλύτερη ζημιά ενός trade ήταν {m['worst_trade_pct']:.2f}%. Το όριο είναι {rules['risk_per_trade_pct']}%.")

    # 5. Καλύτερη μέρα
    if m["best_day_share_pct"] is None:
        add("Καλύτερη μέρα (consistency)", "INFO", "Δεν υπάρχει καθαρό κέρδος, οπότε δεν υπολογίζεται.")
    elif m["best_day_share_pct"] > rules["best_day_max_pct"]:
        add("Καλύτερη μέρα (consistency)", "WARN",
            f"Η καλύτερη μέρα είναι {m['best_day_share_pct']}% του συνολικού κέρδους. Η NLF ζητά το πολύ {rules['best_day_max_pct']}% για πληρωμή. "
            "Σε σύντομα τεστ το ποσοστό βγαίνει πιο ψηλό.")
    else:
        add("Καλύτερη μέρα (consistency)", "PASS",
            f"Η καλύτερη μέρα είναι {m['best_day_share_pct']}% του κέρδους (όριο {rules['best_day_max_pct']}%).")

    # 6. Συναλλαγές για πληρωμή
    need = rules["qualifying_wins_needed"]
    st = "PASS" if m["qualifying_wins"] >= need else "INFO"
    add("Κερδισμένες συναλλαγές για πληρωμή", st,
        f"{m['qualifying_wins']} συναλλαγές με κέρδος τουλάχιστον {m['qualifying_amount']:.2f}. Χρειάζονται {need} (και να κλείνουν πριν ανοίξει η επόμενη).")

    # 7. Κριτήρια αξιοπιστίας
    pf = m.get("profit_factor_raw", m["profit_factor"])
    if pf is None or pf < rules["min_profit_factor"]:
        add("Profit factor (κέρδη ÷ ζημιές)", "FAIL", f"{pf} (ζητάμε τουλάχιστον {rules['min_profit_factor']}).")
    elif pf < rules["min_profit_factor"] + 0.1:
        add("Profit factor (κέρδη ÷ ζημιές)", "WARN",
            f"{pf}. Περνά οριακά (ζητάμε τουλάχιστον {rules['min_profit_factor']}). Μικρή αύξηση κόστους μπορεί να το κατεβάσει.")
    else:
        add("Profit factor (κέρδη ÷ ζημιές)", "PASS", f"{pf} (ζητάμε τουλάχιστον {rules['min_profit_factor']}).")

    q = m.get("history_quality_pct")
    if q is None:
        add("Ποιότητα ιστορικού", "INFO", "Η αναφορά δεν δίνει ποιότητα ιστορικού.")
    elif q < rules["min_history_quality"]:
        add("Ποιότητα ιστορικού", "WARN",
            f"Μόνο {q:g}% των δεδομένων είναι πραγματικά ticks (ζητάμε τουλάχιστον {rules['min_history_quality']}%). "
            "Το υπόλοιπο φτιάχνεται από το MT5 και το αποτέλεσμα είναι λιγότερο αξιόπιστο.")
    else:
        add("Ποιότητα ιστορικού", "PASS", f"{q:g}% πραγματικά ticks.")

    if m["gross_before_costs"] and m["gross_before_costs"] > 0:
        costs = -(m["commission_total"] + m["swap_total"])
        share = costs / m["gross_before_costs"] * 100
        add("Κόστη (προμήθειες και swap)", "WARN" if share > 20 else "INFO",
            f"Προμήθειες {m['commission_total']:.2f} και swap {m['swap_total']:.2f}. Είναι {share:.1f}% του κέρδους πριν τα κόστη. "
            "Με μεγαλύτερο spread ή swap το αποτέλεσμα μειώνεται.")

    if m["trades"] < rules["min_trades"]:
        add("Αριθμός συναλλαγών", "FAIL",
            f"{m['trades']} συναλλαγές. Κάτω από {rules['min_trades']} το αποτέλεσμα μπορεί να είναι τύχη.")
    else:
        add("Αριθμός συναλλαγών", "PASS", f"{m['trades']} συναλλαγές (ελάχιστο {rules['min_trades']}).")

    bad_years = [y for y, v in m["years"].items() if v <= 0]
    if bad_years:
        add("Κέρδος σε κάθε έτος", "FAIL", "Δεν υπάρχει κέρδος στα έτη: " + ", ".join(bad_years))
    elif len(m["years"]) < 2:
        add("Κέρδος σε κάθε έτος", "INFO", "Το τεστ καλύπτει λιγότερο από 2 ημερολογιακά έτη. Δοκίμασε μεγαλύτερη περίοδο.")
    else:
        add("Κέρδος σε κάθε έτος", "PASS", "Υπάρχει κέρδος σε όλα τα έτη του τεστ.")

    if m["t_stat"] is not None:
        st = "PASS" if m["t_stat"] >= 2 else "WARN"
        add("Στατιστική σημαντικότητα (t-stat)", st,
            f"t = {m['t_stat']}. Πάνω από 2 σημαίνει ότι το μέσο κέρδος δύσκολα είναι τύχη.")

    statuses = [c["status"] for c in checks]
    hard = {"Ελάχιστη διάρκεια συναλλαγής", "Ημερήσιο όριο ζημιάς", "Συνολικό όριο ζημιάς"}
    if any(c["status"] == "FAIL" and c["name"] in hard for c in checks):
        verdict = "Απόρριψη"
    elif "FAIL" in statuses:
        verdict = "Διόρθωση"
    elif "WARN" in statuses:
        verdict = "Υποψήφιο με επιφυλάξεις"
    else:
        verdict = "Υποψήφιο"
    return checks, verdict


def render_markdown(runs):
    """runs: λίστα από dict με ea_name, symbol, timeframe, date_from, date_to, metrics (dict) και verdict."""
    out = ["# Σύγκριση EA", "",
           "Το αποτέλεσμα ενός backtest δεν εγγυάται μελλοντικό κέρδος. Το equity drawdown προέρχεται από την αναφορά MT5.", "",
           "| EA | Σύμβολο | Απόφαση | Καθαρό κέρδος | Profit factor | Συναλλαγές | Max DD (balance) | Καλύτερη μέρα |",
           "|---|---|---|---|---|---|---|---|"]
    for r in runs:
        m = r.get("metrics") or {}
        if "error" in m or not m:
            out.append(f"| {r['ea_name']} | {r.get('symbol','')} | Χωρίς αποτέλεσμα | | | | | |")
            continue
        out.append(f"| {r['ea_name']} | {r.get('symbol','')} {r.get('timeframe','')} | {r.get('verdict','')} | "
                   f"{m['net_profit']} ({m['net_profit_pct']}%) | {m['profit_factor']} | {m['trades']} | "
                   f"{m['balance_dd_abs']} ({m['balance_dd_pct']}%) | {m['best_day_share_pct']}% |")
    for r in runs:
        m = r.get("metrics") or {}
        if "checks" not in m:
            continue
        out += ["", f"## {r['ea_name']}", f"Απόφαση: **{m['verdict']}**", ""]
        for c in m["checks"]:
            out.append(f"- {c['status']}: {c['name']}. {c['text']}")
    return "\n".join(out) + "\n"
