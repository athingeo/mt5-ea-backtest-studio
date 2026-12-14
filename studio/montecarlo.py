"""Monte Carlo: ξαναπαίζει τις συναλλαγές του τεστ σε άλλη σειρά και μετράει πόσες φορές θα παραβιαζόταν ένα όριο.

Τι κάνει διαφορετικά από ένα απλό ανακάτεμα συναλλαγών:
- Ανακατεύει ολόκληρες ΜΕΡΕΣ. Έτσι οι 2 συναλλαγές της ίδιας μέρας μένουν μαζί και ο ημερήσιος έλεγχος έχει νόημα.
- Η δεύτερη μέθοδος παίρνει ΜΠΛΟΚ από συνεχόμενες μέρες. Έτσι κρατά τις σειρές ηττών που έγιναν στην πραγματικότητα.
  Σε ένα EA που χάνει σε σειρές, ένα απλό ανακάτεμα δείχνει πιο ήρεμη εικόνα από την αληθινή.

Όριο: χρησιμοποιεί μόνο τις κλεισμένες συναλλαγές. Η ζημιά των ανοιχτών θέσεων δεν φαίνεται, άρα ο πραγματικός κίνδυνος
είναι ίδιος ή λίγο μεγαλύτερος από τον υπολογισμένο."""
import random
from collections import OrderedDict

ITERATIONS = 3000
BLOCK_DAYS = 5
SEED = 20261214


def _day_lists(trades):
    days = OrderedDict()
    for t in sorted(trades, key=lambda x: x["close"]):
        days.setdefault(t["close"].date(), []).append(t["net"])
    return list(days.values())


def _percentile(sorted_vals, p):
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * p / 100.0
    lo = int(k)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def _simulate(days, order_fn, start, daily_limit, max_limit, iterations, rng):
    n_days = len(days)
    static_breach = trailing_breach = daily_breach = 0
    max_dds, finals = [], []
    floor_static = start - max_limit
    for _ in range(iterations):
        bal = peak = start
        worst_dd = 0.0
        s_hit = t_hit = d_hit = False
        for idx in order_fn(n_days, rng):
            day_high = bal
            for net in days[idx]:
                bal += net
                if bal > day_high:
                    day_high = bal
                if day_high - bal >= daily_limit:
                    d_hit = True
                if bal > peak:
                    peak = bal
                dd = peak - bal
                if dd > worst_dd:
                    worst_dd = dd
                if bal <= floor_static:
                    s_hit = True
        if worst_dd >= max_limit:
            t_hit = True
        static_breach += s_hit
        trailing_breach += t_hit
        daily_breach += d_hit
        max_dds.append(worst_dd)
        finals.append(bal - start)
    max_dds.sort()
    finals.sort()
    pct = 100.0 / iterations
    return {
        "p_static": round(static_breach * pct, 1),
        "p_trailing": round(trailing_breach * pct, 1),
        "p_daily": round(daily_breach * pct, 1),
        "dd_median_pct": round(_percentile(max_dds, 50) / start * 100, 2),
        "dd_p95_pct": round(_percentile(max_dds, 95) / start * 100, 2),
        "dd_p99_pct": round(_percentile(max_dds, 99) / start * 100, 2),
        "profit_p05": round(_percentile(finals, 5), 0),
        "profit_p50": round(_percentile(finals, 50), 0),
        "profit_p95": round(_percentile(finals, 95), 0),
        "p_loss": round(sum(1 for f in finals if f < 0) * pct, 1),
    }


def _order_days(n_days, rng):
    return [rng.randrange(n_days) for _ in range(n_days)]


def _order_blocks(n_days, rng, k=BLOCK_DAYS):
    k = max(1, min(k, n_days))
    out = []
    while len(out) < n_days:
        s = rng.randrange(0, n_days - k + 1)
        out.extend(range(s, s + k))
    return out[:n_days]


def run_monte_carlo(trades, rules, start, iterations=ITERATIONS, seed=SEED):
    days = _day_lists(trades)
    if len(days) < 20:
        return {"ok": False, "reason": f"Μόνο {len(days)} ημέρες με συναλλαγές. Χρειάζονται τουλάχιστον 20 για Monte Carlo."}
    daily_limit = start * rules["daily_dd_pct"] / 100
    max_limit = start * rules["max_dd_pct"] / 100
    res = {"ok": True, "iterations": iterations, "days": len(days), "block_days": BLOCK_DAYS,
           "daily_limit": round(daily_limit, 2), "max_limit": round(max_limit, 2)}
    res["days_shuffle"] = _simulate(days, _order_days, start, daily_limit, max_limit, iterations, random.Random(seed))
    res["blocks"] = _simulate(days, _order_blocks, start, daily_limit, max_limit, iterations, random.Random(seed + 1))
    return res
