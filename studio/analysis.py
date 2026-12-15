"""Υπολογισμός αριθμών και έλεγχος κανόνων Prop Firm από μια αναφορά MT5.

Όριο που πρέπει να ξέρεις: η αναφορά MT5 δεν έχει το equity (κέρδος με τις ανοιχτές θέσεις) μέρα με τη μέρα.
Η αναφορά δίνει μόνο το συνολικό μέγιστο equity drawdown. Οι έλεγχοι ημερήσιου και συνολικού drawdown
το χρησιμοποιούν όπου γίνεται και δηλώνουν ΑΒΕΒΑΙΟ όπου δεν γίνεται."""
import math
import statistics
from collections import defaultdict

from .equity import analyze_equity, parse_equity_csv
from .montecarlo import run_monte_carlo
from .report import first_number, paren_pct, parse_duration, percent_in
from .stress import stress_test


def _round(x, n=2):
    return None if x is None else round(float(x), n)


def analyze(parsed, rules, equity_path=None):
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

    # Σειρές ηττών: πόσο κοστίζει η χειρότερη σειρά συνεχόμενων συναλλαγών (όχι μόνο ηττών).
    losing_runs = []
    cur = 0
    for x in nets:
        if x < 0:
            cur += 1
        else:
            if cur:
                losing_runs.append(cur)
            cur = 0
    if cur:
        losing_runs.append(cur)
    worst_window = {}
    for k in (2, 5, 10):
        if n >= k:
            worst_window[str(k)] = round(min(sum(nets[i:i + k]) for i in range(n - k + 1)), 2)
    streaks = {"runs_ge5": sum(1 for r in losing_runs if r >= 5), "worst_window": worst_window}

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
        "streaks": streaks,
    }
    m["equity"] = None
    if equity_path:
        try:
            m["equity"] = analyze_equity(parse_equity_csv(equity_path), rules, start)
            m["equity"]["file"] = str(equity_path)
        except Exception as e:
            m["equity"] = {"error": str(e)}
    m["mc"] = run_monte_carlo(trades, rules, start)
    m["stress"] = stress_test(trades, rules, start, parsed["meta"].get("symbol", "") or (trades[0]["symbol"] if trades else ""),
                              float(rules.get("stress_contract_size", 100)))
    m["checks"], m["verdict"] = evaluate(m, rules)
    return m


def _equity_coverage(m, eqm):
    """Κείμενο προειδοποίησης όταν το αρχείο equity δεν καλύπτει όλη την περίοδο της αναφοράς ή δεν ταιριάζει με αυτήν."""
    from datetime import date
    try:
        f_rep, l_rep = date.fromisoformat(m["first_trade"]), date.fromisoformat(m["last_trade"])
        f_eq, l_eq = date.fromisoformat(eqm["first"]), date.fromisoformat(eqm["last"])
    except Exception:
        return ""
    notes = []
    if (f_eq - f_rep).days > 14 or (l_rep - l_eq).days > 14:
        notes.append(f" ΠΡΟΣΟΧΗ: το αρχείο equity καλύπτει μόνο {eqm['first']} έως {eqm['last']}, ενώ η αναφορά καλύπτει "
                     f"{m['first_trade']} έως {m['last_trade']}. Το ημερήσιο όριο ελέγχθηκε μόνο για αυτό το διάστημα. "
                     "Αν το αρχείο είναι από άλλο τεστ (άλλη περίοδο ή άλλη έκδοση του EA), τα αποτελέσματα μπορεί να διαφέρουν.")
    else:
        expected = m["start_balance"] + m["net_profit"]
        if abs(eqm["end_balance"] - expected) > 0.02 * m["start_balance"]:
            notes.append(f" ΠΡΟΣΟΧΗ: το τελικό balance του αρχείου equity ({eqm['end_balance']:.2f}) διαφέρει από της αναφοράς "
                         f"({expected:.2f}). Το αρχείο μάλλον δεν είναι από το ίδιο τεστ.")
    return "".join(notes)


def evaluate(m, rules):
    checks = []

    def add(name, status, text):
        checks.append({"name": name, "status": status, "text": text})

    start = m["start_balance"]
    daily_limit = start * rules["daily_dd_pct"] / 100
    max_limit = start * rules["max_dd_pct"] / 100
    eq_dd = m["report_equity_dd_abs"]
    eqm = m.get("equity")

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
    elif eqm and "error" not in eqm:
        drop, dpct = eqm["worst_intraday_drop"], eqm["worst_intraday_drop_pct"]
        base = (f"Από το γράφημα equity ({eqm['points']} σημεία, {eqm['days']} ημέρες, από {eqm['first']} έως {eqm['last']}) "
                f"η χειρότερη πτώση μέσα σε μία μέρα από το υψηλό της ημέρας ήταν {drop:.2f} ({dpct:.2f}% του κεφαλαίου) "
                f"στις {eqm['worst_intraday_day']}. Το όριο είναι {daily_limit:.2f} ({rules['daily_dd_pct']}%).")
        tail = (" Το αρχείο έχει σημεία μόνο όταν αλλάζει κάτι, άρα η πραγματική πτώση μπορεί να είναι λίγο μεγαλύτερη. "
                "Η μέρα μετρήθηκε με την ώρα του tester, που μπορεί να διαφέρει από την ώρα της NLF.")
        cov = _equity_coverage(m, eqm)
        listing = "".join(
            f" {x['date']}: υψηλό {x['high']:.2f} στις {x['high_time'][11:]} ({x['high_time'][:10]}), "
            f"χαμηλό {x['low']:.2f} στις {x['low_time'][11:]} ({x['low_time'][:10]}), πτώση {x['drop']:.2f} ({x['pct']}%)"
            f"{'' if x['certain'] else ' [ΑΒΕΒΑΙΗ: το υψηλό είναι από άλλη μέρα]'}."
            for x in eqm["over_days"][:4])
        if eqm["days_over_certain"] > 0:
            add("Ημερήσιο όριο ζημιάς", "FAIL",
                base + f" {eqm['days_over_certain']} μέρες ξεπέρασαν σίγουρα το όριο, {eqm['days_over_uncertain']} ίσως.{listing}" + cov + tail)
        elif eqm["days_over_uncertain"] > 0:
            add("Ημερήσιο όριο ζημιάς", "WARN",
                base + f" {eqm['days_over_uncertain']} μέρες φαίνεται να ξεπερνούν το όριο, αλλά το υψηλό ανήκει σε προηγούμενη μέρα "
                       f"(π.χ. θέση ανοιχτή σε Σαββατοκύριακο). Σύμφωνα με το FAQ της NLF το ημερήσιο όριο μηδενίζεται στο κλείσιμο της αγοράς, άρα πιθανότατα δεν είναι παραβίαση. Δεν είναι όμως βέβαιο.{listing}" + cov + tail)
        elif drop >= 0.7 * daily_limit or cov:
            add("Ημερήσιο όριο ζημιάς", "WARN",
                base + (" Είναι πάνω από το 70% του ορίου." if drop >= 0.7 * daily_limit else "") + cov + tail)
        else:
            add("Ημερήσιο όριο ζημιάς", "PASS", base + tail)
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
            "Δεν μπορώ να ξέρω αν έγινε μέσα στην ίδια μέρα. ΑΒΕΒΑΙΟ: πρόσθεσε το αρχείο equity από το tab Γράφημα του tester "
            "(κουμπί «Προσθήκη equity» στα Αποτελέσματα) για να μετρηθεί.")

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
            "Το FAQ της NLF (Instant Flex) γράφει ότι το συνολικό όριο είναι static.")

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

    # Σειρές ηττών
    st = m.get("streaks") or {}
    if st:
        ww = st.get("worst_window", {})
        parts = [f"{k} συνεχόμενες συναλλαγές: {v:.2f} ({-v / start * 100:.2f}% του κεφαλαίου)" for k, v in ww.items() if v < 0]
        add("Σειρές ηττών", "INFO",
            f"Μεγαλύτερη σειρά ηττών: {m['longest_losing_streak']}. Σειρές με 5 ή περισσότερες ήττες: {st.get('runs_ge5', 0)}. "
            + ("Χειρότερο αποτέλεσμα ανά ομάδα: " + "; ".join(parts) + "." if parts else "")
            + " Το όριο 2 ηττών της ημέρας που έχουν κάποια EA δεν σταματά σειρές που απλώνονται σε πολλές μέρες.")

    # Monte Carlo
    mc = m.get("mc")
    if mc and mc.get("ok"):
        b = mc["blocks"]
        mode = rules["max_dd_mode"]
        ps, pt = b["p_static"], b["p_trailing"]
        txt = (f"Σε {mc['iterations']} ξαναπαιγμένες εκδοχές του τεστ (μπλοκ {mc['block_days']} ημερών, κρατά τις σειρές ηττών): "
               f"παραβίαση static ορίου {ps}%, trailing ορίου {pt}%. Χειρότερο drawdown στο 95% των περιπτώσεων: {b['dd_p95_pct']}% του κεφαλαίου. "
               f"Μόνο κλεισμένες συναλλαγές, άρα ο πραγματικός κίνδυνος είναι ίδιος ή λίγο μεγαλύτερος.")
        p = ps if mode == "static" else pt if mode == "trailing" else max(ps, pt)
        if p > 20:
            status = "FAIL" if mode in ("static", "trailing") else "WARN"
        elif p > 5:
            status = "WARN"
        else:
            status = "PASS"
        if mode == "unknown" and pt > 5 >= ps:
            txt += " Το αποτέλεσμα εξαρτάται από το αν το όριο της NLF είναι static ή trailing."
        add("Monte Carlo: συνολικό όριο", status, txt)
        pd_ = b["p_daily"]
        add("Monte Carlo: ημερήσιο όριο", "WARN" if pd_ > 5 else "PASS",
            f"Πιθανότητα να ξεπεραστεί το ημερήσιο όριο ({rules['daily_dd_pct']}%) σε κάποια μέρα: {pd_}% (με κλεισμένες συναλλαγές).")
    elif mc and mc.get("reason"):
        add("Monte Carlo", "INFO", mc["reason"])

    # Stress test κόστους
    sx = m.get("stress")
    if sx and sx.get("ok"):
        if sx["pf_below_at_zero"]:
            add("Αντοχή σε επιπλέον κόστος", "WARN",
                f"Με τον δικό μας υπολογισμό το profit factor είναι ήδη κάτω από {sx['min_pf']} χωρίς επιπλέον κόστος.")
        else:
            pb = sx["pf_break"]
            status = "WARN" if pb < 0.20 else "PASS"
            add("Αντοχή σε επιπλέον κόστος", status,
                f"Το profit factor πέφτει κάτω από {sx['min_pf']} αν κάθε συναλλαγή χάσει επιπλέον {pb:.2f}$ στην τιμή του χρυσού "
                f"(με τα μέσα lots {sx['avg_lots']} είναι περίπου {pb * sx['contract'] * sx['avg_lots']:.2f}$ ανά συναλλαγή). "
                + (f"Το καθαρό κέρδος μηδενίζεται στα {sx['profit_break']:.2f}$. " if sx.get("profit_break") else "")
                + "Στον πραγματικό λογαριασμό το spread και το slippage είναι συνήθως μεγαλύτερα από το τεστ.")
    elif sx and sx.get("reason"):
        add("Αντοχή σε επιπλέον κόστος", "INFO", sx["reason"])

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


def render_extra(m):
    """Γραμμές κειμένου για τα νέα μέρη (equity, Monte Carlo, stress test). Χρησιμοποιείται από την εφαρμογή και το .md."""
    out = []
    eq = m.get("equity")
    if eq and "error" not in eq:
        out += ["", "EQUITY από το γράφημα του tester:",
                f"  Χειρότερη πτώση μέσα στη μέρα: {eq['worst_intraday_drop']} ({eq['worst_intraday_drop_pct']}%) στις {eq['worst_intraday_day']}. "
                f"Ημέρες πάνω από το όριο: {eq['days_over_daily_limit']}.",
                f"  Πτώση από την κορυφή: {eq['peak_drawdown']} ({eq['peak_drawdown_pct']}%). Πτώση κάτω από το αρχικό κεφάλαιο: {eq['drawdown_from_start']}.",
                f"  Σημεία: {eq['points']} σε {eq['days']} ημέρες ({eq['points_per_day']} ανά ημέρα)."]
    elif eq and "error" in eq:
        out += ["", f"EQUITY: δεν διαβάστηκε. {eq['error']}"]
    mc = m.get("mc")
    if mc and mc.get("ok"):
        out += ["", f"MONTE CARLO ({mc['iterations']} επαναλήψεις, {mc['days']} ημέρες συναλλαγών, όριο συνολικό {mc['max_limit']}, ημερήσιο {mc['daily_limit']}):",
                "  Μέθοδος                     Static  Trailing  Ημερήσιο  DD 95%   Κέρδος 5%/50%/95%"]
        for label, key in (("Ανακάτεμα ημερών", "days_shuffle"), (f"Μπλοκ {mc['block_days']} ημερών", "blocks")):
            r = mc[key]
            out.append(f"  {label:<26}  {r['p_static']:>5}%  {r['p_trailing']:>7}%  {r['p_daily']:>7}%  {r['dd_p95_pct']:>5}%   "
                       f"{r['profit_p05']:.0f} / {r['profit_p50']:.0f} / {r['profit_p95']:.0f}")
        out.append("  Τα μπλοκ κρατούν τις σειρές ηττών και είναι πιο αυστηρά. Μετράνε μόνο κλεισμένες συναλλαγές.")
    sx = m.get("stress")
    if sx and sx.get("ok"):
        out += ["", f"STRESS TEST ΚΟΣΤΟΥΣ (μέσα lots {sx['avg_lots']}, επιπλέον κόστος σε $ τιμής ανά ουγγιά):",
                "  Επιπλέον   $ ανά trade   Καθαρό κέρδος   Profit factor   Max DD (κλεισμένα)"]
        for r in sx["rows"]:
            out.append(f"  {r['extra']:<9.2f}  {r['cost_per_trade']:>11.2f}   {r['net']:>13.2f}   {str(r['pf']):>13}   {r['dd']:>9.2f} ({r['dd_pct']}%)")
        out.append("  Το profit factor εδώ είναι δικός μας υπολογισμός από τις συναλλαγές και διαφέρει λίγο από του MT5.")
    return out


def render_markdown(runs):
    """runs: λίστα από dict με ea_name, symbol, timeframe, date_from, date_to, metrics (dict) και verdict."""
    out = ["# Σύγκριση EA", "",
           "Το αποτέλεσμα ενός backtest δεν εγγυάται μελλοντικό κέρδος. Το equity drawdown προέρχεται από την αναφορά MT5.", "",
           "| EA | Σύμβολο | Περίοδος | Απόφαση | Καθαρό κέρδος | Profit factor | Συναλλαγές | Max DD (balance) | Καλύτερη μέρα |",
           "|---|---|---|---|---|---|---|---|---|"]
    for r in runs:
        m = r.get("metrics") or {}
        per = f"{r.get('date_from') or ''} έως {r.get('date_to') or ''}".strip() if r.get("date_from") else ""
        if "error" in m or not m:
            out.append(f"| {r['ea_name']} | {r.get('symbol','')} | {per} | Χωρίς αποτέλεσμα | | | | | |")
            continue
        out.append(f"| {r['ea_name']} | {r.get('symbol','')} {r.get('timeframe','')} | {per} | {r.get('verdict','')} | "
                   f"{m['net_profit']} ({m['net_profit_pct']}%) | {m['profit_factor']} | {m['trades']} | "
                   f"{m['balance_dd_abs']} ({m['balance_dd_pct']}%) | {m['best_day_share_pct']}% |")
    for r in runs:
        m = r.get("metrics") or {}
        if "checks" not in m:
            continue
        per = f" ({r['date_from']} έως {r['date_to']})" if r.get("date_from") else ""
        out += ["", f"## {r['ea_name']}{per}", f"Απόφαση: **{m['verdict']}**", ""]
        for c in m["checks"]:
            out.append(f"- {c['status']}: {c['name']}. {c['text']}")
        extra = render_extra(m)
        if extra:
            out += ["", "```"] + [x for x in extra if x != ""] + ["```"]
    return "\n".join(out) + "\n"
