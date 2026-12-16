"""Όλα όσα αγγίζουν το MetaTrader 5: φάκελοι, μεταγλώττιση, αρχείο ρυθμίσεων, εκκίνηση tester."""
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

IS_WIN = sys.platform.startswith("win")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WIN else 0

# Τρεις τρόποι να γράψεις τη διαδρομή του EA στο αρχείο ρυθμίσεων.
# Η τεκμηρίωση της MetaQuotes δίνει παράδειγμα σχετικό με τον φάκελο MQL5\Experts.
# Αν ο πρώτος δεν δουλέψει στο δικό σου MT5, η εφαρμογή δοκιμάζει αυτόματα τους επόμενους.
EA_STYLES = [
    "{rel}.ex5",
    "Experts\\{rel}.ex5",
    "{rel}",
    "{name}.ex5",      # το EA αντιγράφεται και στον κεντρικό φάκελο MQL5\\Experts
    "{name}",
]
EA_SUBFOLDER = "BacktestStudio"


def safe_name(text):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", text) or "EA"


def validate_terminal(path):
    p = Path(path)
    return p.exists() and p.is_file() and p.name.lower() in ("terminal64.exe", "terminal.exe")


def read_text_any(path):
    data = Path(path).read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="ignore")
    if data[:3] == b"\xef\xbb\xbf":
        return data[3:].decode("utf-8", errors="ignore")
    if b"\x00" in data[:200]:
        return data.decode("utf-16-le", errors="ignore")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="ignore")


def _norm(p):
    return os.path.normcase(os.path.normpath(str(p).strip().strip("﻿"))).rstrip("\\/")


def find_data_dir(terminal_path):
    """Φάκελος δεδομένων του terminal (εκεί που βρίσκεται το MQL5).
    Κανονική εγκατάσταση: %APPDATA%\\MetaQuotes\\Terminal\\<id> (το origin.txt γράφει τον φάκελο εγκατάστασης).
    Portable εγκατάσταση: ο φάκελος εγκατάστασης."""
    install = Path(terminal_path).parent
    appdata = os.environ.get("APPDATA")
    if appdata:
        root = Path(appdata) / "MetaQuotes" / "Terminal"
        if root.is_dir():
            for origin in root.glob("*/origin.txt"):
                try:
                    first = read_text_any(origin).strip().splitlines()[0]
                except Exception:
                    continue
                if _norm(first) == _norm(install):
                    return origin.parent
    if (install / "MQL5").is_dir():
        return install
    return None


def process_running(image_name):
    """True/False αν τρέχει διεργασία με αυτό το όνομα. None αν δεν μπορεί να ελεγχθεί."""
    if not IS_WIN:
        return None
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {image_name}", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW).stdout
        return image_name.lower() in out.lower()
    except Exception:
        return None


def terminal_running(terminal_path):
    """True αν τρέχει ήδη MT5 από τον ίδιο φάκελο. Δύο αντίγραφα από τον ίδιο φάκελο δεν τρέχουν μαζί."""
    if not IS_WIN:
        return False
    try:
        name = Path(terminal_path).name
        cmd = ["powershell", "-NoProfile", "-Command",
               f"(Get-CimInstance Win32_Process -Filter \"name='{name}'\").ExecutablePath"]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW).stdout
        mine = _norm(terminal_path)
        return any(_norm(line) == mine for line in out.splitlines() if line.strip())
    except Exception:
        return False


def find_metaeditor(terminal_path):
    folder = Path(terminal_path).parent
    for name in ("MetaEditor64.exe", "metaeditor64.exe", "MetaEditor.exe", "metaeditor.exe"):
        c = folder / name
        if c.exists():
            return c
    return None


def compile_ea(ea_path, terminal_path, log=print):
    """Μεταγλωττίζει ένα .mq5 με το MetaEditor του MT5, μέσα στον φάκελο δεδομένων (ώστε να βρίσκονται τα include).
    Επιστρέφει dict: ok, ex5 (διαδρομή), errors, warnings (αριθμοί ή None), text (log του MetaEditor), rel."""
    data = find_data_dir(terminal_path)
    if data is None:
        raise RuntimeError("Δεν βρέθηκε ο φάκελος δεδομένων αυτού του MT5. Άνοιξε το MT5 μία φορά κανονικά και ξαναδοκίμασε.")
    ea = Path(ea_path)
    if ea.suffix.lower() != ".mq5":
        raise ValueError("Η μεταγλώττιση θέλει αρχείο .mq5.")
    metaeditor = find_metaeditor(terminal_path)
    if not metaeditor:
        raise FileNotFoundError("Δεν βρέθηκε το MetaEditor δίπλα στο MT5. Χρειάζεται για αρχεία .mq5.")
    experts = data / "MQL5" / "Experts" / EA_SUBFOLDER
    experts.mkdir(parents=True, exist_ok=True)
    base = safe_name(ea.stem)
    source = experts / f"{base}.mq5"
    shutil.copy2(ea, source)
    for inc in ea.parent.glob("*.mqh"):          # τοπικά αρχεία include δίπλα στο .mq5
        try:
            shutil.copy2(inc, experts / inc.name)
        except OSError:
            pass
    compiled = experts / f"{base}.ex5"
    if compiled.exists():
        compiled.unlink()
    logfile = experts / f"{base}_compile.log"
    if logfile.exists():
        logfile.unlink()
    args = [str(metaeditor)]
    if is_portable_copy(terminal_path):
        args.append("/portable")
    args += [f"/compile:{source}", f"/log:{logfile}"]
    started = time.time()
    subprocess.run(args, capture_output=True, text=True, timeout=300, creationflags=NO_WINDOW)
    text = read_text_any(logfile) if logfile.exists() else ""
    m = re.search(r"(\d+)\s+error", text)
    errors = int(m.group(1)) if m else None
    m = re.search(r"(\d+)\s+warning", text)
    warnings = int(m.group(1)) if m else None
    fresh = compiled.exists() and compiled.stat().st_mtime >= started - 2
    ok = fresh and errors in (0, None)
    ex5_copy = ""
    if ok:
        try:                                      # αντίγραφο .ex5 δίπλα στο αρχικό .mq5
            shutil.copy2(compiled, ea.with_suffix(".ex5"))
            ex5_copy = str(ea.with_suffix(".ex5"))
        except OSError:
            pass
        log(f"Μεταγλώττιση OK: {compiled.name}")
    return {"ok": ok, "ex5": str(compiled) if fresh else "", "ex5_copy": ex5_copy, "errors": errors,
            "warnings": warnings, "text": text, "rel": f"{EA_SUBFOLDER}\\{base}"}


def prepare_ea(ea_path, terminal_path, log=print):
    """Αντιγράφει (ή μεταγλωττίζει) το EA στον φάκελο δεδομένων του MT5.
    Επιστρέφει το σχετικό όνομα χωρίς επέκταση, π.χ. BacktestStudio\\MyEA."""
    data = find_data_dir(terminal_path)
    if data is None:
        raise RuntimeError("Δεν βρέθηκε ο φάκελος δεδομένων αυτού του MT5. Άνοιξε το MT5 μία φορά κανονικά και ξαναδοκίμασε.")
    ea = Path(ea_path)
    base = safe_name(ea.stem)
    if ea.suffix.lower() == ".ex5":
        experts = data / "MQL5" / "Experts" / EA_SUBFOLDER
        experts.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ea, experts / f"{base}.ex5")
        return f"{EA_SUBFOLDER}\\{base}"
    if ea.suffix.lower() != ".mq5":
        raise ValueError("Το EA πρέπει να είναι αρχείο .ex5 ή .mq5.")
    res = compile_ea(ea, terminal_path, log)
    if not res["ok"]:
        raise RuntimeError("Η μεταγλώττιση του .mq5 απέτυχε.\n" + res["text"][-1800:])
    return res["rel"]


def ea_missing(text, name):
    """True αν το tester log λέει ότι δεν βρέθηκε το αρχείο του EA με αυτό το όνομα."""
    n = name.lower()
    for line in text.splitlines():
        l = line.lower()
        if "not found" in l and n in l:
            return True
    return False


def make_fail_check(terminal_path, log_state, name, with_symbol=False, wait=15, term_state=None):
    """Φτιάχνει συνάρτηση για το run_tester: True όταν το tester log λέει ότι λείπει το EA (ή το σύμβολο)
    και 15 δευτερόλεπτα μετά δεν τρέχει ακόμα κανένας tester agent. Έτσι δεν κόβεται ένα τεστ που ξεκίνησε κανονικά."""
    seen = {"t": None}

    def check():
        text = tester_log_since(terminal_path, log_state)
        bad = (ea_missing(text, name) or (with_symbol and diagnose_log(text) == "symbol")
               or diagnose_log(terminal_log_since(terminal_path, term_state)) == "auth")
        if not bad:
            seen["t"] = None
            return False
        if seen["t"] is None:
            seen["t"] = time.time()
        if process_running("metatester64.exe") is True:
            return False
        return time.time() - seen["t"] >= wait
    return check


def ensure_root_copy(terminal_path, rel):
    """Αντιγράφει το μεταγλωττισμένο EA και στον φάκελο MQL5\\Experts (για τις μορφές διαδρομής χωρίς υποφάκελο)."""
    data = find_data_dir(terminal_path)
    src = data / "MQL5" / "Experts" / f"{rel}.ex5"
    dst = data / "MQL5" / "Experts" / Path(rel.replace("\\", "/")).name
    dst = dst.with_suffix(".ex5")
    if src.is_file():
        shutil.copy2(src, dst)


def describe_ea_location(terminal_path, rel):
    """Κείμενο για το Log: πού περιμένει η εφαρμογή το EA και αν υπάρχει εκεί."""
    data = find_data_dir(terminal_path)
    if data is None:
        return "Φάκελος δεδομένων MT5: δεν βρέθηκε."
    f = data / "MQL5" / "Experts" / f"{rel}.ex5"
    mode = "φορητό αντίγραφο" if is_portable_copy(terminal_path) else "κανονική εγκατάσταση"
    return f"MT5: {terminal_path} ({mode}). Φάκελος δεδομένων: {data}. Αρχείο EA: {f} ({'υπάρχει' if f.is_file() else 'ΔΕΝ υπάρχει'})."


def copy_set_file(set_path, terminal_path):
    """Αντιγράφει αρχείο .set στο MQL5\\Profiles\\Tester. Επιστρέφει μόνο το όνομα αρχείου."""
    data = find_data_dir(terminal_path)
    dest_dir = data / "MQL5" / "Profiles" / "Tester"
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = safe_name(Path(set_path).stem) + ".set"
    shutil.copy2(set_path, dest_dir / name)
    return name


def make_tester_ini(expert_value, symbol, timeframe, date_from, date_to,
                    deposit, currency, leverage, model, report_name, set_name=None, keep_open=False,
                    optimization=0, criterion=0):
    lines = [
        "[Tester]",
        f"Expert={expert_value}",
    ]
    if set_name:
        lines.append(f"ExpertParameters={set_name}")
    lines += [
        f"Symbol={symbol}",
        f"Period={timeframe}",
        f"Model={model}",
        f"FromDate={date_from.replace('-', '.')}",
        f"ToDate={date_to.replace('-', '.')}",
        "ForwardMode=0",
        f"Deposit={deposit}",
        f"Currency={currency}",
        f"Leverage={leverage}",
        f"Optimization={int(optimization)}",
    ]
    if optimization:
        lines.append(f"OptimizationCriterion={int(criterion)}")
    lines += [
        "Visual=0",
        "UseLocal=1",
        "UseRemote=0",
        "UseCloud=0",
        f"Report={report_name}",
        "ReplaceReport=1",
        f"ShutdownTerminal={0 if keep_open else 1}",
        "",
    ]
    return "\n".join(lines)


def find_report(terminal_path, report_name, since, suffixes=(".htm", ".html")):
    """Ψάχνει την αναφορά στον φάκελο εγκατάστασης και στον φάκελο δεδομένων."""
    install = Path(terminal_path).parent
    data = find_data_dir(terminal_path)
    folders = [install]
    if data:
        folders += [data, data / "Tester"]
    best = None
    for f in folders:
        if not f.is_dir():
            continue
        for p in f.glob(f"{report_name}*"):
            if p.suffix.lower() in suffixes and p.stat().st_mtime >= since - 5:
                if best is None or p.stat().st_mtime > best.stat().st_mtime:
                    best = p
    return best


def tester_log_tail(terminal_path, lines=12):
    data = find_data_dir(terminal_path)
    if not data:
        return ""
    logs = sorted((data / "Tester" / "logs").glob("*.log"), key=lambda p: p.stat().st_mtime) \
        if (data / "Tester" / "logs").is_dir() else []
    if not logs:
        return ""
    try:
        return "\n".join(read_text_any(logs[-1]).splitlines()[-lines:])
    except Exception:
        return ""


def _tester_logs(terminal_path):
    data = find_data_dir(terminal_path)
    d = data / "Tester" / "logs" if data else None
    if not d or not d.is_dir():
        return []
    return sorted(d.glob("*.log"), key=lambda p: p.stat().st_mtime)


def tester_log_state(terminal_path):
    """Θέση του τέλους του tester log πριν ξεκινήσει ένα τεστ."""
    logs = _tester_logs(terminal_path)
    if not logs:
        return None
    return (str(logs[-1]), logs[-1].stat().st_size)


def tester_log_since(terminal_path, state):
    """Μόνο το κείμενο που προστέθηκε στο tester log μετά από το state."""
    logs = _tester_logs(terminal_path)
    if not logs:
        return ""
    newest = logs[-1]
    start = state[1] if state and Path(state[0]) == newest else 0
    try:
        raw = newest.read_bytes()[start:]
    except Exception:
        return ""
    if raw[:2] == b"\xff\xfe":
        return raw.decode("utf-16", errors="ignore")
    if start % 2:
        raw = raw[1:]
    if b"\x00" in raw[:200]:
        return raw.decode("utf-16-le", errors="ignore")
    return raw.decode("utf-8", errors="ignore")


def terminal_log_since(terminal_path, state):
    """Κείμενο που προστέθηκε στο γενικό log του MT5 (φάκελος logs) μετά από το state."""
    data = find_data_dir(terminal_path)
    d = data / "logs" if data else None
    if not d or not d.is_dir():
        return ""
    logs = sorted(d.glob("*.log"), key=lambda p: p.stat().st_mtime)
    if not logs:
        return ""
    newest = logs[-1]
    start = state[1] if state and Path(state[0]) == newest else 0
    try:
        raw = newest.read_bytes()[start:]
    except Exception:
        return ""
    if raw[:2] == b"\xff\xfe":
        return raw.decode("utf-16", errors="ignore")
    if start % 2:
        raw = raw[1:]
    if b"\x00" in raw[:200]:
        return raw.decode("utf-16-le", errors="ignore")
    return raw.decode("utf-8", errors="ignore")


def terminal_log_state(terminal_path):
    data = find_data_dir(terminal_path)
    d = data / "logs" if data else None
    logs = sorted(d.glob("*.log"), key=lambda p: p.stat().st_mtime) if d and d.is_dir() else []
    return (str(logs[-1]), logs[-1].stat().st_size) if logs else None


AUTH_MESSAGE = ("Το MT5 δεν μπορεί να συνδεθεί στον λογαριασμό (Invalid account ή λάθος στοιχεία). Χωρίς σύνδεση δεν γίνονται τεστ. "
                "Άνοιξε το MT5, συνδέσου με έναν ενεργό ή demo λογαριασμό του ίδιου broker και ξαναδοκίμασε.")


def diagnose_log(text):
    """Επιστρέφει auth, symbol, ea_not_found ή None από το κείμενο του log."""
    t = text.lower()
    if "authorization on" in t and "failed" in t:
        return "auth"
    if "cannot select symbol" in t or ("symbol" in t and "not exist" in t):
        return "symbol"
    if "not found" in t and ".ex5" in t:
        return "ea_not_found"
    return None


def ea_loaded(text):
    t = text.lower()
    return ".ex5" in t and "x64" in t and "not found" not in t


def clean_log(text, lines=12):
    """Κρατά μόνο την ώρα και το μήνυμα κάθε γραμμής του log."""
    out = []
    for line in text.splitlines():
        parts = line.split("\t")
        out.append(" ".join(p.strip() for p in parts[2:]) if len(parts) >= 4 else line.strip())
    return "\n".join(l for l in out if l)[-1500:] if lines else ""


def list_symbols(terminal_path):
    """Ονόματα συμβόλων που έχει ιστορικό αυτό το MT5 (φάκελοι bases\\<server>\\history). Καλύτερη προσπάθεια."""
    data = find_data_dir(terminal_path)
    names = set()
    if not data:
        return []
    for bases_name in ("bases", "Bases"):
        bases = data / bases_name
        if not bases.is_dir():
            continue
        for server in bases.iterdir():
            if not server.is_dir():
                continue
            for sub_name in ("history", "History", "ticks", "Ticks"):
                d = server / sub_name
                if d.is_dir():
                    names.update(p.name for p in d.iterdir() if p.is_dir())
    return sorted(names, key=lambda n: (0 if ("XAU" in n.upper() or "GOLD" in n.upper()) else 1, n.lower()))


def run_tester(terminal_path, ini_path, cancel=lambda: False, start_grace=180, timeout=4 * 3600, log=print,
               report_ready=None, holder=None, fail_check=None):
    """Ξεκινά το MT5 με το αρχείο ρυθμίσεων και περιμένει.
    Επιστρέφει: finished, not_started, timeout ή cancelled.
    Με report_ready (λειτουργία «άφησε το MT5 ανοιχτό») το MT5 δεν κλείνει μόνο του.
    Τότε το τεστ θεωρείται τελειωμένο όταν εμφανιστεί η αναφορά και το MT5 μένει ανοιχτό.
    Το holder (λίστα) παίρνει τη διεργασία του MT5 ώστε να περιμένουμε μέχρι να το κλείσει ο χρήστης."""
    args = [str(terminal_path)]
    if is_portable_copy(terminal_path):
        args.append("/portable")
    args.append(f"/config:{ini_path}")
    proc = subprocess.Popen(args,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if holder is not None:
        holder.append(proc)
    t0 = time.time()
    agent_seen = False
    last_check = 0.0
    seen_size = None
    seen_since = 0.0
    last_fail_check = 0.0

    def stop():
        try:
            proc.terminate()
            proc.wait(timeout=20)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    while True:
        if cancel():
            stop()
            return "cancelled"
        if proc.poll() is not None:
            return "finished"
        if fail_check is not None and time.time() - t0 < 120 and time.time() - last_fail_check > 3:
            last_fail_check = time.time()
            try:
                failed = fail_check()
            except Exception:
                failed = False
            if failed:
                stop()
                return "failed"
        if report_ready is not None:
            rp = report_ready()
            if rp:
                try:
                    size = Path(rp).stat().st_size
                except OSError:
                    size = None
                if size and size == seen_size:
                    if time.time() - seen_since >= 3:
                        return "finished"
                else:
                    seen_size = size
                    seen_since = time.time()
        elapsed = time.time() - t0
        if not agent_seen and time.time() - last_check > 5:
            last_check = time.time()
            running = process_running("metatester64.exe")
            if running is True:
                agent_seen = True
            elif running is False and elapsed > start_grace:
                stop()
                return "not_started"
        if elapsed > timeout:
            stop()
            return "timeout"
        time.sleep(1)


def wait_until_closed(proc, cancel=lambda: False, poll=1.0):
    """Περιμένει να κλείσει ο χρήστης το MT5. Επιστρέφει True αν έκλεισε, False αν ακυρώθηκε η αναμονή."""
    while proc.poll() is None:
        if cancel():
            return False
        time.sleep(poll)
    return True


# ---------- Ξεχωριστό (portable) αντίγραφο του MT5 για τα τεστ ----------
PORTABLE_MARKER = "BacktestStudioCopy.txt"
_COPY_SKIP_DIRS = {"logs", "tester", "crashes"}
_DATA_MQL5_PARTS = ("Include", "Libraries", "Indicators", "Presets", "Files", "Scripts", "Images")


def is_portable_copy(terminal_path):
    """True αν ο φάκελος είναι αντίγραφο που έφτιαξε αυτή η εφαρμογή. Ξεκινά με /portable."""
    try:
        return (Path(terminal_path).parent / PORTABLE_MARKER).is_file()
    except OSError:
        return False


def _dir_size(path, skip=lambda p: False):
    total = 0
    for root, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if d.lower() != "logs" and not (Path(root) == Path(path) and skip(Path(root) / d))]
        for f in files:
            try:
                total += (Path(root) / f).stat().st_size
            except OSError:
                pass
    return total


def estimate_copy_size(terminal_path):
    """Επιστρέφει (bytes χωρίς ιστορικό, bytes ιστορικού bases) για να ενημερωθεί ο χρήστης πριν την αντιγραφή."""
    install = Path(terminal_path).parent
    data = find_data_dir(terminal_path)
    base = _dir_size(install, skip=lambda p: p.name.lower() in _COPY_SKIP_DIRS or p.name.lower() == "bases")
    hist = 0
    for root in {install, data} - {None}:
        b = Path(root) / "bases"
        if b.is_dir():
            hist += _dir_size(b)
    return base, hist


def _copy_tree(src, dst, skip_names, log=None, top=True):
    """Αντιγράφει φάκελο. Τα skip_names ισχύουν μόνο στο πρώτο επίπεδο. Οι φάκελοι logs δεν αντιγράφονται πουθενά."""
    Path(dst).mkdir(parents=True, exist_ok=True)
    for entry in os.scandir(src):
        if entry.is_dir(follow_symlinks=False):
            low = entry.name.lower()
            if low == "logs" or (top and low in skip_names):
                continue
            _copy_tree(entry.path, Path(dst) / entry.name, skip_names, log, top=False)
        else:
            try:
                shutil.copy2(entry.path, Path(dst) / entry.name)
            except OSError as e:
                if log:
                    log(f"Παραλείπεται {entry.name}: {e}")


def create_portable_copy(terminal_path, dest_root, copy_history=False, log=print, cancel=lambda: False):
    """Φτιάχνει ξεχωριστό portable αντίγραφο του MT5 μέσα στο dest_root.
    Επιστρέφει τη διαδρομή του terminal64.exe του αντιγράφου.
    Το αντίγραφο ΔΕΝ παίρνει τα charts του κανονικού MT5, άρα κανένα EA δεν τρέχει live μέσα του."""
    src_exe = Path(terminal_path)
    install = src_exe.parent
    data = find_data_dir(terminal_path)
    dest = Path(dest_root) / safe_name(install.name + "_BacktestCopy")
    if dest.exists():
        raise RuntimeError(f"Υπάρχει ήδη αντίγραφο στο {dest}. Διάλεξέ το από τη λίστα ή σβήσε τον φάκελο.")
    skip = set(_COPY_SKIP_DIRS)
    if not copy_history:
        skip.add("bases")
    log("Αντιγραφή αρχείων προγράμματος MT5...")
    # δεν αντιγράφουμε το MQL5\\Experts και τα Profiles\\Charts του εγκατεστημένου MT5
    try:
        _copy_tree(install, dest, skip, log)
    except Exception:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    if cancel():
        shutil.rmtree(dest, ignore_errors=True)
        raise RuntimeError("Η αντιγραφή ακυρώθηκε.")
    if data is not None and _norm(data) != _norm(install):
        log("Αντιγραφή ρυθμίσεων σύνδεσης και βιβλιοθηκών από το φάκελο δεδομένων...")
        cfg = Path(data) / "config"
        if cfg.is_dir():
            _copy_tree(cfg, dest / "config", {"logs"}, log)
        for part in _DATA_MQL5_PARTS:
            sp = Path(data) / "MQL5" / part
            if sp.is_dir():
                _copy_tree(sp, dest / "MQL5" / part, set(), log)
        if copy_history and (Path(data) / "bases").is_dir():
            log("Αντιγραφή ιστορικού (μπορεί να πάρει λίγη ώρα)...")
            _copy_tree(Path(data) / "bases", dest / "bases", set(), log)
    (dest / "MQL5").mkdir(exist_ok=True)
    # ασφάλεια: κανένα chart ή EA από το κανονικό MT5
    charts = dest / "MQL5" / "Profiles" / "Charts"
    if charts.is_dir():
        shutil.rmtree(charts, ignore_errors=True)
    (dest / PORTABLE_MARKER).write_text(
        "Αντίγραφο MT5 που φτιάχτηκε από το MT5 EA Backtest Studio, μόνο για backtest.\n"
        f"Πηγή: {install}\n", encoding="utf-8")
    exe = dest / src_exe.name
    if not exe.is_file():
        raise RuntimeError("Η αντιγραφή δεν ολοκληρώθηκε σωστά: λείπει το " + src_exe.name)
    log(f"Το αντίγραφο είναι έτοιμο: {exe}")
    return str(exe)


def open_portable_copy(terminal_path):
    """Ανοίγει το αντίγραφο κανονικά (για να συνδεθείς μία φορά στον λογαριασμό)."""
    return subprocess.Popen([str(terminal_path), "/portable"])
