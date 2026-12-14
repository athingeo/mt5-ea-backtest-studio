"""Μία πλήρης εργασία: προετοιμασία EA, τεστ στο MT5, ανάγνωση αναφοράς, ανάλυση."""
import shutil
import time
from datetime import datetime
from pathlib import Path

from . import mt5
from .analysis import analyze
from .config import JOBS_DIR
from .report import parse_report


def run_job(job, cancel=lambda: False, log=print):
    """job: dict με terminal, ea, set_file, settings, rules, ea_style.
    Επιστρέφει dict: status, report_path, metrics, verdict, log, ea_style, ini_path."""
    terminal = job["terminal"]
    s = job["settings"]
    result = {"status": "", "report_path": "", "metrics": None, "verdict": "", "log": "",
              "ea_style": job.get("ea_style", 0), "ini_path": ""}

    if not mt5.validate_terminal(terminal):
        result["status"] = "Σφάλμα"
        result["log"] = "Η διαδρομή του MT5 δεν είναι πια έγκυρη."
        return result
    if mt5.terminal_running(terminal):
        result["status"] = "Σφάλμα"
        result["log"] = "Αυτό το MT5 είναι ήδη ανοιχτό. Κλείσε το και ξαναδοκίμασε. Δύο αντίγραφα από τον ίδιο φάκελο δεν τρέχουν μαζί."
        return result

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    tag = f"BS_{stamp}_{mt5.safe_name(Path(job['ea']).stem)[:24]}"
    job_dir = JOBS_DIR / tag
    job_dir.mkdir(parents=True, exist_ok=True)

    try:
        rel = mt5.prepare_ea(job["ea"], terminal, log)
        set_name = mt5.copy_set_file(job["set_file"], terminal) if job.get("set_file") else None
    except Exception as e:
        result["status"] = "Σφάλμα"
        result["log"] = str(e)
        return result

    keep_open = bool(s.get("keep_open"))
    holder = []
    styles = list(range(len(mt5.EA_STYLES)))
    first = job.get("ea_style", 0)
    new_log = ""
    log_state = None
    order = styles[first:] + styles[:first]
    t0 = time.time()
    report = None
    outcome = ""
    for idx in order:
        expert_value = mt5.EA_STYLES[idx].format(rel=rel)
        ini_text = mt5.make_tester_ini(expert_value, s["symbol"], s["timeframe"], s["date_from"], s["date_to"],
                                       f"{float(s['deposit']):.2f}", s["currency"], s["leverage"], s["model"],
                                       tag, set_name, keep_open=keep_open)
        ini_path = job_dir / f"tester_{idx}.ini"
        ini_path.write_text(ini_text, encoding="utf-8")
        result["ini_path"] = str(ini_path)
        log(f"Εκκίνηση MT5 tester (τρόπος διαδρομής EA {idx + 1} από {len(order)})...")
        started = time.time()
        log_state = mt5.tester_log_state(terminal)
        ready = (lambda st=started: mt5.find_report(terminal, tag, st)) if keep_open else None
        outcome = mt5.run_tester(terminal, ini_path, cancel=cancel, log=log,
                                 report_ready=ready, holder=holder if keep_open else None)
        if outcome == "cancelled":
            result["status"] = "Ακυρώθηκε"
            return result
        report = mt5.find_report(terminal, tag, started)
        if report:
            result["ea_style"] = idx
            break
        new_log = mt5.tester_log_since(terminal, log_state)
        diag = mt5.diagnose_log(new_log)
        if diag == "symbol":
            if mt5.ea_loaded(new_log):
                result["ea_style"] = idx
            known = [n for n in mt5.list_symbols(terminal) if "XAU" in n.upper() or "GOLD" in n.upper()][:8]
            result["status"] = "Λάθος σύμβολο"
            result["log"] = (f"Το MT5 δεν βρίσκει το σύμβολο «{s['symbol']}» στον broker αυτού του λογαριασμού. "
                             "Το EA φορτώθηκε σωστά. Γράψε το ακριβές όνομα όπως φαίνεται στο Market Watch του MT5 "
                             "(Ctrl+M, δεξί κλικ, Symbols). Ο χρυσός έχει συχνά άλλο όνομα, π.χ. GOLD ή XAUUSD με κατάληξη."
                             + (f"\nΜε ιστορικό σε αυτό το MT5: {', '.join(known)}" if known else ""))
            return result
        if outcome == "timeout":
            break
        if diag == "ea_not_found" or not new_log.strip():
            log("Δεν βγήκε αναφορά. Δοκιμάζω άλλη μορφή διαδρομής EA.")
            continue
        break

    if not report:
        result["status"] = "Δεν ξεκίνησε" if outcome == "not_started" else "Χωρίς αναφορά"
        tail = mt5.clean_log(new_log) if new_log.strip() else mt5.tester_log_tail(terminal)
        result["log"] = ("Το MT5 δεν παρήγαγε αναφορά. Έλεγξε ότι υπάρχει ιστορικό για την περίοδο "
                         "και ότι ο λογαριασμός είναι συνδεδεμένος στο MT5.\n"
                         + (f"Μηνύματα του tester log:\n{tail}" if tail else ""))
        return result

    if keep_open and holder:
        result["proc"] = holder[-1]
    kept = job_dir / ("report" + report.suffix)
    shutil.copy2(report, kept)
    result["report_path"] = str(kept)
    try:
        parsed = parse_report(kept)
        metrics = analyze(parsed, job["rules"])
    except Exception as e:
        result["status"] = "Σφάλμα ανάγνωσης"
        result["log"] = f"Η αναφορά αποθηκεύτηκε αλλά δεν διαβάστηκε: {e}"
        return result
    result["metrics"] = metrics
    if "error" in metrics:
        result["status"] = "Χωρίς συναλλαγές"
        result["log"] = metrics["error"]
    else:
        result["status"] = "Ολοκληρώθηκε"
        result["verdict"] = metrics["verdict"]
    return result


def analyze_existing(report_path, rules, equity_path=None):
    parsed = parse_report(report_path)
    return analyze(parsed, rules, equity_path), parsed["meta"]
