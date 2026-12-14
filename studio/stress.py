"""Stress test κόστους: τι γίνεται αν το spread, το slippage ή η προμήθεια είναι μεγαλύτερα από το τεστ.

Το backtest συνήθως έχει καλύτερες συνθήκες από τον πραγματικό λογαριασμό. Εδώ προσθέτουμε κόστος σε κάθε συναλλαγή,
με βάση τα ΠΡΑΓΜΑΤΙΚΑ lots της αναφοράς, και βλέπουμε πότε σπάνε τα κριτήρια.

Μονάδα: «επιπλέον κόστος σε $ τιμής ανά ουγγιά». Παράδειγμα: 0,20 σημαίνει ότι κάθε συναλλαγή χάνει επιπλέον 0,20$ στην τιμή
του χρυσού. Με 1 lot (100 ουγγιές) αυτό είναι 20$. Ισχύει για χρυσό (XAU, GOLD)."""

STEPS = [0.0, 0.10, 0.20, 0.30, 0.50]


def is_gold(symbol):
    s = (symbol or "").upper()
    return "XAU" in s or "GOLD" in s


def _stats(nets, start):
    gp = sum(x for x in nets if x > 0)
    gl = -sum(x for x in nets if x < 0)
    pf = gp / gl if gl > 0 else None
    bal = peak = start
    dd = 0.0
    for x in nets:
        bal += x
        peak = max(peak, bal)
        dd = max(dd, peak - bal)
    return {"net": round(sum(nets), 2), "pf": round(pf, 3) if pf is not None else None,
            "dd": round(dd, 2), "dd_pct": round(dd / start * 100, 2)}


def _pf_at(nets, vols, step, contract):
    adj = [n - step * contract * v for n, v in zip(nets, vols)]
    gp = sum(x for x in adj if x > 0)
    gl = -sum(x for x in adj if x < 0)
    return gp / gl if gl > 0 else float("inf")


def stress_test(trades, rules, start, symbol, contract=100.0):
    if not is_gold(symbol):
        return {"ok": False, "reason": "Το stress test κόστους είναι έτοιμο μόνο για χρυσό (XAU ή GOLD). "
                                       "Για άλλα σύμβολα το μέγεθος του συμβολαίου διαφέρει."}
    if not trades:
        return {"ok": False, "reason": "Δεν υπάρχουν συναλλαγές."}
    ordered = sorted(trades, key=lambda t: t["close"])
    nets = [t["net"] for t in ordered]
    vols = [t["volume"] for t in ordered]
    avg_lots = sum(vols) / len(vols)
    rows = []
    for step in STEPS:
        adj = [n - step * contract * v for n, v in zip(nets, vols)]
        row = _stats(adj, start)
        row["extra"] = step
        row["cost_per_trade"] = round(step * contract * avg_lots, 2)
        rows.append(row)

    # Πόσο επιπλέον κόστος αντέχει πριν το profit factor πέσει κάτω από το όριο;
    min_pf = rules["min_profit_factor"]
    pf_break = None
    if _pf_at(nets, vols, 0.0, contract) >= min_pf:
        lo, hi = 0.0, 5.0
        for _ in range(40):
            mid = (lo + hi) / 2
            if _pf_at(nets, vols, mid, contract) >= min_pf:
                lo = mid
            else:
                hi = mid
        pf_break = round(lo, 3)
    total_vol = sum(vols)
    profit_break = round(sum(nets) / (contract * total_vol), 3) if total_vol > 0 and sum(nets) > 0 else None
    return {"ok": True, "rows": rows, "avg_lots": round(avg_lots, 3), "contract": contract,
            "pf_break": pf_break, "profit_break": profit_break, "min_pf": min_pf,
            "pf_below_at_zero": pf_break is None}
