"""Μία πλήρης εργασία: προετοιμασία EA, τεστ στο MT5, ανάγνωση αναφοράς, ανάλυση."""
import shutil
import time
from datetime import datetime
from pathlib import Path

from . import mt5
from .analysis import analyze
from .config import JOBS_DIR
from .report import parse_report
from .optimizer import EmptyResults, parse_opt_xml


_START_FAIL_WORDS = ("initialization failed", "init failed", "initialization", "failed", "cannot", "can't",
                     "error", "stopped", "invalid", "not exist", "unknown")


def report_not_started(parsed):
    """True όταν η αναφορά είναι άδεια επειδή το τεστ δεν έτρεξε ποτέ.
    Το MT5 γράφει τότε αρχική κατάθεση 0.00, 0 ράβδους και καμία συμφωνία."""
    initial = parsed.get("initial_deposit")
    return initial is not None and initial <= 0 and not parsed.get("deals")


def not_started_message(log_text):
    """Μήνυμα για τεστ που δεν ξεκίνησε, με τις γραμμές του tester log που μοιάζουν με αιτία."""
    msg = ("Το τεστ δεν έτρεξε καθόλου: η αναφορά έχει 0 ράβδους και αρχική κατάθεση 0.00. "
           "Συνήθως ο EA σταματά στην εκκίνηση. Συχνές αιτίες:\n"
           "1. Λάθος όνομα συμβόλου μέσα στα inputs του ίδιου του EA (π.χ. InpSymbols=EURUSD ενώ ο broker έχει EURUSD.i).\n"
           "2. Δείκτης ή αρχείο που δεν φορτώνει.\n"
           "3. Αρχείο .set με λάθος τιμές.\n"
           "Άνοιξε τα inputs του EA στο MT5, διόρθωσέ τα, σώσε νέο .set και ξαναδοκίμασε.")
    lines = []
    for raw in (log_text or "").splitlines():
        line = raw.strip()
        low = line.lower()
        if line and any(w in low for w in _START_FAIL_WORDS) and "farm" not in low and "cloud" not in low:
            parts = line.split("\t")
            lines.append(" ".join(x.strip() for x in parts[2:]) if len(parts) >= 4 else line)
    if lines:
        msg += "\nΓραμμές από το Log του tester που ίσως δείχνουν την αιτία:\n" + "\n".join(lines[-8:])
    else:
        msg += "\nΤο Log του tester δεν έγραψε σαφή αιτία. Άνοιξέ το στο MT5 (Strategy Tester, καρτέλα Journal)."
    return msg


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
        name = rel.split("\\")[-1]
        if "{name}" in mt5.EA_STYLES[idx]:
            mt5.ensure_root_copy(terminal, rel)
        expert_value = mt5.EA_STYLES[idx].format(rel=rel, name=name)
        ini_text = mt5.make_tester_ini(expert_value, s["symbol"], s["timeframe"], s["date_from"], s["date_to"],
                                       f"{float(s['deposit']):.2f}", s["currency"], s["leverage"], s["model"],
                                       tag, set_name, keep_open=keep_open)
        ini_path = job_dir / f"tester_{idx}.ini"
        ini_path.write_text(ini_text, encoding="utf-8")
        result["ini_path"] = str(ini_path)
        log(f"Εκκίνηση MT5 tester (τρόπος διαδρομής EA {idx + 1} από {len(order)}): Expert={expert_value}")
        started = time.time()
        log_state = mt5.tester_log_state(terminal)
        ready = (lambda st=started: mt5.find_report(terminal, tag, st)) if keep_open else None
        term_state = mt5.terminal_log_state(terminal)
        fail = mt5.make_fail_check(terminal, log_state, name, with_symbol=True, term_state=term_state)
        outcome = mt5.run_tester(terminal, ini_path, cancel=cancel, log=log,
                                 report_ready=ready, holder=holder if keep_open else None, fail_check=fail)
        if outcome == "cancelled":
            result["status"] = "Ακυρώθηκε"
            return result
        report = mt5.find_report(terminal, tag, started)
        if report:
            result["ea_style"] = idx
            break
        if mt5.diagnose_log(mt5.terminal_log_since(terminal, term_state)) == "auth":
            result["status"] = "Χωρίς σύνδεση"
            result["log"] = mt5.AUTH_MESSAGE
            return result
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
        log(mt5.describe_ea_location(terminal, rel))
        result["status"] = "Δεν ξεκίνησε" if outcome == "not_started" else "Χωρίς αναφορά"
        tail = mt5.clean_log(new_log) if new_log.strip() else mt5.tester_log_tail(terminal)
        result["log"] = ("Το MT5 δεν παρήγαγε αναφορά. Έλεγξε ότι υπάρχει ιστορικό για την περίοδο "
                         "και ότι ο λογαριασμός είναι συνδεδεμένος στο MT5.\n"
                         + mt5.describe_ea_location(terminal, rel) + "\n"
                         + (f"Μηνύματα του tester log:\n{tail}" if tail else ""))
        return result

    if keep_open and holder:
        result["proc"] = holder[-1]
    kept = job_dir / ("report" + report.suffix)
    shutil.copy2(report, kept)
    result["report_path"] = str(kept)
    try:
        parsed = parse_report(kept)
    except Exception as e:
        result["status"] = "Σφάλμα ανάγνωσης"
        result["log"] = f"Η αναφορά αποθηκεύτηκε αλλά δεν διαβάστηκε: {e}"
        return result
    if report_not_started(parsed):
        result["status"] = "Ο EA δεν ξεκίνησε"
        result["log"] = not_started_message(mt5.tester_log_since(terminal, log_state))
        return result
    try:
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
    if report_not_started(parsed):
        return {"error": not_started_message("")}, parsed["meta"]
    return analyze(parsed, rules, equity_path), parsed["meta"]


def run_optimization(job, cancel=lambda: False, log=print):
    """Τρέχει optimization στο MT5 για μία περίοδο. job: terminal, ea, set_file (με εύρη), settings, ea_style.
    settings έχουν επιπλέον: optimization (1 πλήρης, 2 genetic) και criterion.
    Επιστρέφει dict: status, passes, info, xml_path, log, ea_style, job_dir."""
    terminal = job["terminal"]
    s = job["settings"]
    result = {"status": "", "passes": [], "info": {}, "xml_path": "", "log": "",
              "ea_style": job.get("ea_style", 0), "job_dir": ""}
    if not mt5.validate_terminal(terminal):
        result["status"] = "Σφάλμα"
        result["log"] = "Η διαδρομή του MT5 δεν είναι πια έγκυρη."
        return result
    if mt5.terminal_running(terminal):
        result["status"] = "Σφάλμα"
        result["log"] = ("Αυτό το MT5 είναι ήδη ανοιχτό. Κλείσε το ή χρησιμοποίησε αντίγραφο για τεστ "
                         "(καρτέλα MT5 Terminals).")
        return result
    if not job.get("set_file"):
        result["status"] = "Σφάλμα"
        result["log"] = "Χρειάζεται αρχείο .set με τα εύρη των παραμέτρων."
        return result
    tag = f"BSO_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{mt5.safe_name(Path(job['ea']).stem)[:24]}"
    job_dir = JOBS_DIR / tag
    job_dir.mkdir(parents=True, exist_ok=True)
    result["job_dir"] = str(job_dir)
    try:
        rel = mt5.prepare_ea(job["ea"], terminal, log)
        set_name = mt5.copy_set_file(job["set_file"], terminal)
    except Exception as e:
        result["status"] = "Σφάλμα"
        result["log"] = str(e)
        return result
    first = job.get("ea_style", 0)
    order = list(range(len(mt5.EA_STYLES)))
    order = order[first:] + order[:first]
    xml = None
    new_log = ""
    outcome = ""
    keep_open = bool(job.get("keep_open", True))
    for idx in order:
        name = rel.split("\\")[-1]
        if "{name}" in mt5.EA_STYLES[idx]:
            mt5.ensure_root_copy(terminal, rel)
        expert_value = mt5.EA_STYLES[idx].format(rel=rel, name=name)
        ini_text = mt5.make_tester_ini(expert_value, s["symbol"], s["timeframe"], s["date_from"], s["date_to"],
                                       f"{float(s['deposit']):.2f}", s["currency"], s["leverage"], s["model"],
                                       tag, set_name, keep_open=keep_open, optimization=s.get("optimization", 2),
                                       criterion=s.get("criterion", 0))
        ini_path = job_dir / f"optimizer_{idx}.ini"
        ini_path.write_text(ini_text, encoding="utf-8")
        log(f"Εκκίνηση optimization στο MT5 (τρόπος διαδρομής EA {idx + 1} από {len(order)}): Expert={expert_value}. Μπορεί να πάρει ώρες...")
        started = time.time()
        log_state = mt5.tester_log_state(terminal)
        ready = None
        if keep_open:
            # Με ανοιχτό MT5: το optimization θεωρείται τελειωμένο όταν εμφανιστεί το XML (τουλάχιστον 45 δευτερόλεπτα μετά την εκκίνηση).
            ready = lambda: (mt5.find_report(terminal, tag, started, suffixes=(".xml",)) if time.time() - started > 45 else None)
        term_state = mt5.terminal_log_state(terminal)
        fail = mt5.make_fail_check(terminal, log_state, name, term_state=term_state)
        outcome = mt5.run_tester(terminal, ini_path, cancel=cancel, log=log, start_grace=300, timeout=24 * 3600,
                                 report_ready=ready, fail_check=fail)
        if outcome == "cancelled":
            result["status"] = "Ακυρώθηκε"
            return result
        xml = mt5.find_report(terminal, tag, started, suffixes=(".xml",))
        if xml:
            result["ea_style"] = idx
            break
        if mt5.diagnose_log(mt5.terminal_log_since(terminal, term_state)) == "auth":
            result["status"] = "Χωρίς σύνδεση"
            result["log"] = mt5.AUTH_MESSAGE
            return result
        new_log = mt5.tester_log_since(terminal, log_state)
        diag = mt5.diagnose_log(new_log)
        if diag == "symbol":
            result["status"] = "Λάθος σύμβολο"
            result["log"] = f"Το MT5 δεν βρίσκει το σύμβολο «{s['symbol']}» στον broker αυτού του λογαριασμού."
            return result
        if outcome == "timeout":
            break
        if diag == "ea_not_found" or not new_log.strip():
            continue
        break
    if not xml:
        html = mt5.find_report(terminal, tag, time.time() - 3600 * 24)
        log(mt5.describe_ea_location(terminal, rel))
        result["status"] = "Χωρίς αποτελέσματα"
        tail = mt5.clean_log(new_log) if new_log.strip() else mt5.tester_log_tail(terminal)
        result["log"] = ("Το MT5 δεν έγραψε αρχείο αποτελεσμάτων optimization (XML).\n" + mt5.describe_ea_location(terminal, rel)
                         + (" Βγήκε αναφορά απλού τεστ. Έλεγξε ότι το .set έχει παραμέτρους με τικ στο Optimization." if html else "")
                         + "\nΑν το optimization έτρεξε κανονικά στο MT5, άνοιξε το MT5, πήγαινε στο Strategy Tester, "
                           "καρτέλα Optimization Results, δεξί κλικ, Export to XML, και πάτα «Εισαγωγή αποτελεσμάτων .xml» στην εφαρμογή."
                         + (f"\nΜηνύματα του tester log:\n{tail}" if tail else ""))
        return result
    kept = job_dir / "optimization.xml"
    shutil.copy2(xml, kept)
    result["xml_path"] = str(kept)
    try:
        passes, info = parse_opt_xml(kept)
    except EmptyResults:
        result["status"] = "Χρειάζεται εξαγωγή"
        result["log"] = (
            "Το optimization τελείωσε, αλλά το MT5 έγραψε αρχείο χωρίς αποτελέσματα. Είναι γνωστό πρόβλημα του MT5 "
            "όταν το optimization ξεκινά από εξωτερικό πρόγραμμα, και τα αποτελέσματα υπάρχουν στο παράθυρο του MT5.\n"
            + ("Το MT5 έμεινε ανοιχτό. " if keep_open else
               "Το MT5 έκλεισε μόνο του και τα αποτελέσματα χάθηκαν από την οθόνη. Τρέξε ξανά με τικ στο «Άφησε το MT5 ανοιχτό». ")
            + "Στο MT5 άνοιξε το Strategy Tester, καρτέλα Optimization Results, δεξί κλικ, Export to XML, σώσε το αρχείο "
              "και πάτα «Εισαγωγή αποτελεσμάτων .xml» στην εφαρμογή.")
        return result
    except Exception as e:
        result["status"] = "Σφάλμα ανάγνωσης"
        result["log"] = f"Το αρχείο αποθηκεύτηκε αλλά δεν διαβάστηκε: {e}"
        return result
    result["passes"], result["info"] = passes, info
    result["status"] = "Ολοκληρώθηκε"
    return result
