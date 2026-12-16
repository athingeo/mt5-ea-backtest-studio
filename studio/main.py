import json
import os
import shutil
import sys
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QDate, Qt, QThread, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QApplication, QCheckBox, QComboBox, QDateEdit, QDoubleSpinBox, QFileDialog,
    QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QTableWidget,
    QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from . import APP_TITLE, VERSION
from .analysis import render_extra, render_markdown
from .changelog import CHANGES
from .config import APP_DIR, DEFAULT_RULES, JOBS_DIR, load_config, save_config
from .database import add_run, delete_run, get_run, init_db, list_runs, update_run
from . import mt5
from . import optimizer as opt
from .mt5 import find_data_dir, list_symbols, validate_terminal
from .runner import analyze_existing, run_job, run_optimization

TIMEFRAMES = ["M1", "M2", "M3", "M4", "M5", "M6", "M10", "M12", "M15", "M20", "M30",
              "H1", "H2", "H3", "H4", "H6", "H8", "H12", "D1", "W1", "MN1"]
MODELS = [("Every tick based on real ticks (πιο ακριβές)", "4"),
          ("Every tick", "0"),
          ("1 minute OHLC", "1"),
          ("Open prices only (γρήγορο)", "2")]
STATUS_COLORS = {"PASS": "#6fcf97", "FAIL": "#eb5757", "WARN": "#f2c94c", "INFO": "#9aabba"}
VERDICT_COLORS = {"Απόρριψη": "#eb5757", "Διόρθωση": "#f2994a",
                  "Υποψήφιο με επιφυλάξεις": "#f2c94c", "Υποψήφιο": "#6fcf97"}


def _check_icon():
    """Φτιάχνει μια μικρή εικόνα ✓ (σκούρο τικ) για τα τσεκ, ώστε να φαίνονται καθαρά."""
    from PySide6.QtGui import QPainter, QPen, QPixmap
    path = Path(os.environ.get("TEMP") or os.environ.get("TMPDIR") or "/tmp") / "bs_check.png"
    try:
        pm = QPixmap(18, 18)
        pm.fill(Qt.transparent)
        pt = QPainter(pm)
        pt.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor("#0b2a24"), 2.6)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        pt.setPen(pen)
        pt.drawLine(4, 9, 8, 13)
        pt.drawLine(8, 13, 14, 5)
        pt.end()
        pm.save(str(path), "PNG")
        return str(path).replace("\\", "/")
    except Exception:
        return ""


def style_table(table, row_height=32):
    """Κοινή εμφάνιση πινάκων: ζεβρέ γραμμές, καθαρή επιλογή, χωρίς αριθμούς γραμμών."""
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.setTextElideMode(Qt.ElideRight)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(row_height)
    table.horizontalHeader().setHighlightSections(False)
    table.horizontalHeader().setMinimumSectionSize(50)
    table.setFocusPolicy(Qt.StrongFocus)


def fit_columns(table, stretch_col=None, max_width=380, pad=34):
    """Βάζει σε κάθε στήλη το πλάτος του μεγαλύτερου κειμένου (κεφαλίδα ή κελιά), ώστε να μη κόβεται με «...».
    Η στήλη stretch_col παίρνει τον υπόλοιπο χώρο. Ο χρήστης μπορεί να αλλάξει τα πλάτη με το ποντίκι."""
    from PySide6.QtGui import QFont, QFontMetrics
    table.ensurePolished()
    hdr = table.horizontalHeader()
    hdr.ensurePolished()
    hf = QFont(hdr.font()); hf.setBold(True)
    hm, bm = QFontMetrics(hf), QFontMetrics(table.font())
    n = table.columnCount()
    for c in range(n):
        w = hm.horizontalAdvance(table.horizontalHeaderItem(c).text() if table.horizontalHeaderItem(c) else "") + pad
        for r in range(table.rowCount()):
            it = table.item(r, c)
            if it:
                w = max(w, bm.horizontalAdvance(it.text()) + pad)
                if bm.horizontalAdvance(it.text()) + pad > max_width and not it.toolTip():
                    it.setToolTip(it.text())
        hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.Interactive)
        table.setColumnWidth(c, int(min(w, max_width)))
    if stretch_col is not None:
        hdr.setSectionResizeMode(stretch_col, QHeaderView.ResizeMode.Stretch)
    hdr.setStretchLastSection(stretch_col is None or stretch_col == n - 1)


class SetEditor(QDialog):
    """Φτιάχνει αρχείο .set με εύρη από τα input ενός .mq5. Ο χρήστης βάζει τικ στις παραμέτρους που θέλει να δοκιμάσει."""
    COLS = ["Δοκίμασε", "Παράμετρος", "Περιγραφή", "Τιμή", "Από", "Βήμα", "Έως"]

    def __init__(self, items, ea_name, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Φτιάξε .set για {ea_name}")
        self.resize(1000, 640)
        self.items = items
        self.saved_path = ""
        layout = QVBoxLayout(self)
        info = QLabel("Βάλε τικ στις παραμέτρους που θέλεις να δοκιμάσει το MT5. Η εφαρμογή προτείνει εύρη γύρω από την τιμή του EA, "
                      "τα οποία μπορείς να αλλάξεις. Λίγες παράμετροι δίνουν πιο αξιόπιστο αποτέλεσμα από πολλές. "
                      "Δοκίμασε 3 έως 5. Μην αλλάζεις το ρίσκο ανά συναλλαγή και τα όρια της εταιρείας.")
        info.setWordWrap(True)
        info.setStyleSheet("color:#9aabba;")
        layout.addWidget(info)
        self.table = QTableWidget(len(items), len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        style_table(self.table, row_height=30)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.SelectedClicked
                                   | QAbstractItemView.EditTrigger.EditKeyPressed)
        self.checks = []
        for r, it in enumerate(items):
            cb = QCheckBox()
            cb.setEnabled(it["optimizable"])
            cb.toggled.connect(lambda on, row=r: self._toggled(row, on))
            holder = QWidget()
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(14, 0, 0, 0)
            hl.addWidget(cb)
            self.table.setCellWidget(r, 0, holder)
            self.checks.append(cb)
            label = it["group"] + (": " + it["comment"] if it["comment"] else "") if it["group"] else it["comment"]
            for c, v in ((1, it["name"]), (2, label), (3, it["value"]), (4, ""), (5, ""), (6, "")):
                cell = QTableWidgetItem(v)
                if c in (1, 2):
                    cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if c == 3 and it["kind"] == "bool":
                    cell.setToolTip("Γράψε true ή false")
                self.table.setItem(r, c, cell)
        self.table.setColumnWidth(0, 90)
        self.table.setColumnWidth(1, 190)
        self.table.setColumnWidth(2, 360)
        for c in (3, 4, 5, 6):
            self.table.setColumnWidth(c, 90)
        self.table.itemChanged.connect(lambda _i: self._update_count())
        layout.addWidget(self.table)
        self.count = QLabel("")
        self.count.setWordWrap(True)
        layout.addWidget(self.count)
        bar = QHBoxLayout()
        save = QPushButton("Σώσε .set και χρησιμοποίησέ το")
        save.clicked.connect(self.save)
        cancel = QPushButton("Άκυρο")
        cancel.setObjectName("secondary")
        cancel.clicked.connect(self.reject)
        bar.addWidget(save)
        bar.addWidget(cancel)
        bar.addStretch()
        layout.addLayout(bar)
        self._update_count()

    def _toggled(self, row, on):
        it = self.items[row]
        self.table.blockSignals(True)
        if on:
            if not self.table.item(row, 4).text().strip():
                lo, st, hi = opt.suggest_range(it)
                for c, v in ((4, lo), (5, st), (6, hi)):
                    self.table.item(row, c).setText(v)
        self.table.blockSignals(False)
        self._update_count()

    def rows(self):
        out = []
        for r, it in enumerate(self.items):
            on = self.checks[r].isChecked()
            val = self.table.item(r, 3).text().strip()
            if it["kind"] == "bool":
                val = val.lower()
            out.append({"name": it["name"], "value": val, "optimize": on,
                        "start": self.table.item(r, 4).text().strip(), "step": self.table.item(r, 5).text().strip(),
                        "stop": self.table.item(r, 6).text().strip()})
        return out

    def problems(self):
        msgs = []
        for r, row in enumerate(self.rows()):
            it = self.items[r]
            if it["kind"] in ("int", "float") and opt._to_float(row["value"]) is None:
                msgs.append(f"{row['name']}: η τιμή πρέπει να είναι αριθμός.")
            if it["kind"] == "bool" and row["value"] not in ("true", "false"):
                msgs.append(f"{row['name']}: γράψε true ή false.")
            if row["optimize"]:
                a, s, b = (opt._to_float(row[k]) for k in ("start", "step", "stop"))
                if a is None or s is None or b is None or s <= 0 or b < a:
                    msgs.append(f"{row['name']}: έλεγξε Από, Βήμα και Έως (το βήμα πρέπει να είναι πάνω από 0 και το Έως όχι μικρότερο από το Από).")
        return msgs

    def _update_count(self):
        sel = [r for r in self.rows() if r["optimize"]]
        if not sel:
            self.count.setText("Δεν έχεις επιλέξει καμία παράμετρο.")
            self.count.setStyleSheet("color:#f2c94c;")
            return
        probs = self.problems()
        if probs:
            self.count.setText(probs[0])
            self.count.setStyleSheet("color:#eb5757;")
            return
        n = opt.count_combinations(sel)
        note = ""
        if len(sel) > 5:
            note = " Πάρα πολλές παράμετροι. Αυξάνεται ο κίνδυνος το αποτέλεσμα να ταιριάζει μόνο στο παρελθόν."
        elif n and n > 20000:
            note = " Πολλοί συνδυασμοί. Χρησιμοποίησε Genetic."
        self.count.setText(f"{len(sel)} παράμετροι, {n:,} συνδυασμοί.{note}".replace(",", "."))
        self.count.setStyleSheet("color:#79d3c3;" if not note else "color:#f2c94c;")

    def save(self):
        if not any(c.isChecked() for c in self.checks):
            QMessageBox.warning(self, "Καμία παράμετρος", "Βάλε τικ σε τουλάχιστον μία παράμετρο.")
            return
        probs = self.problems()
        if probs:
            QMessageBox.warning(self, "Έλεγξε τις τιμές", "\n".join(probs[:6]))
            return
        path, _ = QFileDialog.getSaveFileName(self, "Σώσε το .set", "optimization.set", "Set files (*.set)")
        if not path:
            return
        if not path.lower().endswith(".set"):
            path += ".set"
        opt.write_set(path, self.rows(), note="φτιάχτηκε από το .mq5")
        self.saved_path = path
        self.accept()


class CopyWorker(QThread):
    message = Signal(str)
    done = Signal(str, str)     # διαδρομή αντιγράφου, μήνυμα σφάλματος

    def __init__(self, terminal, history):
        super().__init__()
        self.terminal = terminal
        self.history = history
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            exe = mt5.create_portable_copy(self.terminal, APP_DIR / "mt5_copies", self.history,
                                           log=self.message.emit, cancel=lambda: self._cancel)
            self.done.emit(exe, "")
        except Exception as e:
            self.done.emit("", str(e))


class CompileWorker(QThread):
    done = Signal(int, object)

    def __init__(self, jobs, terminal):
        super().__init__()
        self.jobs = jobs          # λίστα (γραμμή, διαδρομή .mq5)
        self.terminal = terminal

    def run(self):
        for row, path in self.jobs:
            try:
                res = mt5.compile_ea(path, self.terminal, log=lambda m: None)
            except Exception as e:
                res = {"ok": False, "errors": None, "warnings": None, "text": str(e), "ex5": "", "ex5_copy": ""}
            self.done.emit(row, res)


class OptWorker(QThread):
    message = Signal(str)
    done = Signal(object)

    def __init__(self, job):
        super().__init__()
        self.job = job
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            res = run_optimization(self.job, cancel=lambda: self._cancel, log=self.message.emit)
        except Exception as e:
            res = {"status": "Σφάλμα", "log": str(e), "passes": [], "info": {}, "xml_path": "",
                   "ea_style": self.job.get("ea_style", 0), "job_dir": ""}
        self.done.emit(res)


class QueueWorker(QThread):
    status = Signal(int, str)
    message = Signal(str)
    job_finished = Signal(int, int, object)   # γραμμή, run_id, αποτέλεσμα
    all_done = Signal()

    def __init__(self, items, base_job):
        super().__init__()
        self.items = items
        self.base_job = base_job
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        for row, run_id, ea, set_file, settings, label in self.items:
            if self._cancel:
                self.status.emit(row, "Ακυρώθηκε")
                continue
            self.status.emit(row, f"Τρέχει {label}...")
            job = dict(self.base_job, ea=ea, set_file=set_file, settings=settings)
            try:
                result = run_job(job, cancel=lambda: self._cancel, log=self.message.emit)
            except Exception as e:
                result = {"status": "Σφάλμα", "log": str(e), "report_path": "", "metrics": None,
                          "verdict": "", "ea_style": job.get("ea_style", 0), "ini_path": ""}
            proc = result.pop("proc", None)
            self.status.emit(row, f"{label}: " + result["status"] + (f" · {result['verdict']}" if result.get("verdict") else ""))
            self.job_finished.emit(row, run_id, result)
            if proc is not None:
                self.status.emit(row, f"{label}: " + result["status"] + " · MT5 ανοιχτό, εξήγαγε το γράφημα και κλείσε το MT5")
                self.message.emit("Το MT5 μένει ανοιχτό. Εξήγαγε το γράφημα (δεξί κλικ στην καρτέλα Γράφημα, "
                                  "μετά εξαγωγή σε CSV) και κλείσε το MT5. Η ουρά συνεχίζει μόλις το κλείσεις.")
                mt5.wait_until_closed(proc, cancel=lambda: self._cancel)
                self.status.emit(row, f"{label}: " + result["status"] + (f" · {result['verdict']}" if result.get("verdict") else ""))
        self.all_done.emit()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_TITLE} · έκδοση {VERSION}")
        self.resize(1180, 820)
        self.cfg = load_config()
        self.worker = None
        self.opt_worker = None
        self.opt_passes = []
        self.opt_ranked = []
        self.opt_ranges = []
        self.oos_dir = None
        init_db()
        self.setStyleSheet("""
            QMainWindow, QWidget { background:#101923; color:#e7edf5; font-size:13px; }
            QGroupBox { border:1px solid #2b3b4d; border-radius:8px; margin-top:10px; padding:12px; font-weight:600; }
            QGroupBox::title { subcontrol-origin:margin; left:12px; padding:0 5px; color:#79d3c3; }
            QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QPlainTextEdit, QTableWidget {
                background:#172433; border:1px solid #34485e; border-radius:5px; padding:5px; color:#eef4fa; }
            QPushButton { background:#236c68; border:0; border-radius:6px; padding:9px 14px; font-weight:600; }
            QPushButton:hover { background:#2d8981; }
            QPushButton:disabled { background:#2a3846; color:#7f8e9c; }
            QPushButton#secondary { background:#26384b; }
            QHeaderView::section { background:#203246; padding:7px; border:0; }
            QTabBar::tab { background:#1b2a3a; padding:10px 18px; margin-right:3px; }
            QTabBar::tab:selected { background:#236c68; }
            QTableWidget { gridline-color:#22344a; alternate-background-color:#142130;
                selection-background-color:#2a8f86; selection-color:#ffffff; outline:0; }
            QTableWidget::item { padding:4px 10px; border:0; }
            QTableWidget::item:hover { background:#1c3044; }
            QTableWidget::item:selected { background:#2a8f86; color:#ffffff; }
            QTableWidget::item:selected:!active { background:#25736d; color:#ffffff; }
            QHeaderView::section { border-right:1px solid #2b3b4d; font-weight:700; }
            QCheckBox { spacing:10px; }
            QCheckBox::indicator { width:18px; height:18px; border:2px solid #9fb3c8; border-radius:4px; background:#e7edf5; }
            QCheckBox::indicator:hover { border-color:#79d3c3; }
            QCheckBox::indicator:checked { background:#2fd6a8; border-color:#e7edf5; image:url(CHECK_ICON); }
            QCheckBox::indicator:disabled { background:#55636f; border-color:#55636f; }
        """.replace("CHECK_ICON", _check_icon()))
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        header = QHBoxLayout()
        title = QLabel("MT5 EA BACKTEST STUDIO")
        title.setStyleSheet("font-size:22px;font-weight:800;color:#79d3c3;")
        header.addWidget(title)
        header.addStretch()
        header.addWidget(QLabel(f"έκδοση {VERSION} · τοπικά στον υπολογιστή σου · χωρίς live trading"))
        root.addLayout(header)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs)
        self._build_queue_tab()
        self._build_results_tab()
        self._build_optimizer_tab()
        self._build_terminals_tab()
        self._build_rules_tab()
        self._build_changelog_tab()
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)
        self.log.setPlaceholderText("Μηνύματα εφαρμογής...")
        root.addWidget(self.log)
        self.refresh_terminals()
        self.refresh_results()

    # ---------- Καρτέλα: Νέα δοκιμή ----------
    def _build_queue_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        s = self.cfg["settings"]
        group = QGroupBox("Ρυθμίσεις (ίδιες για όλα τα EA της ουράς)")
        form = QFormLayout(group)
        self.terminal_combo = QComboBox()
        self.symbol = QComboBox()
        self.symbol.setEditable(True)
        self.symbol.setEditText(s["symbol"])
        self.tf = QComboBox()
        self.tf.addItems(TIMEFRAMES)
        self.tf.setCurrentText(s["timeframe"])
        row = QHBoxLayout()
        self.date_from = QDateEdit()
        self.date_from.setCalendarPopup(True)
        self.date_from.setDate(QDate.fromString(s["date_from"], "yyyy-MM-dd"))
        self.date_to = QDateEdit()
        self.date_to.setCalendarPopup(True)
        self.date_to.setDate(QDate.fromString(s["date_to"], "yyyy-MM-dd") if s["date_to"] else QDate.currentDate())
        row.addWidget(QLabel("Από"))
        row.addWidget(self.date_from)
        row.addWidget(QLabel("Έως"))
        row.addWidget(self.date_to)
        date_wrap = QWidget()
        date_wrap.setLayout(row)
        self.deposit = QDoubleSpinBox()
        self.deposit.setRange(100, 100000000)
        self.deposit.setValue(float(s["deposit"]))
        self.deposit.setSingleStep(1000)
        self.currency = QComboBox()
        self.currency.addItems(["USD", "EUR", "GBP", "JPY", "CHF", "AUD", "CAD"])
        self.currency.setCurrentText(s["currency"])
        self.leverage = QComboBox()
        self.leverage.addItems(["1", "10", "20", "30", "50", "100", "200", "500", "1000"])
        self.leverage.setCurrentText(str(s["leverage"]))
        self.model = QComboBox()
        for label, code in MODELS:
            self.model.addItem(label, code)
        idx = self.model.findData(str(s["model"]))
        self.model.setCurrentIndex(max(idx, 0))
        self.terminal_combo.currentIndexChanged.connect(lambda _i: self.refresh_symbols())
        form.addRow("MT5 terminal", self.terminal_combo)
        form.addRow("Σύμβολο (ακριβές όνομα στο Market Watch του MT5)", self.symbol)
        form.addRow("Timeframe", self.tf)
        form.addRow("Περίοδος τεστ", date_wrap)
        form.addRow("Αρχικό κεφάλαιο", self.deposit)
        form.addRow("Νόμισμα", self.currency)
        form.addRow("Μόχλευση 1:x", self.leverage)
        form.addRow("Μοντέλο ticks", self.model)
        self.split_years = QCheckBox("Τρέξε και ξεχωριστά για κάθε ημερολογιακό έτος (πιο αργό)")
        self.split_years.setToolTip("Κάθε EA τρέχει μία φορά για όλη την περίοδο και μία φορά για κάθε έτος μέσα σε αυτήν. "
                                    "Δείχνει αν το EA δουλεύει σε κάθε χρονιά και όχι μόνο συνολικά.")
        form.addRow("", self.split_years)
        self.keep_open = QCheckBox("Άφησε το MT5 ανοιχτό μετά το τεστ, για να εξάγω το γράφημα equity (.csv)")
        self.keep_open.setToolTip("Το MT5 δεν κλείνει μόνο του. Όταν τελειώσει το τεστ, ανοίγεις την καρτέλα Γράφημα, "
                                  "κάνεις δεξί κλικ και εξάγεις σε CSV. Μετά κλείνεις το MT5 και η ουρά συνεχίζει. "
                                  "Με πολλά τεστ στην ουρά, η εφαρμογή περιμένει εσένα μετά από κάθε τεστ.")
        form.addRow("", self.keep_open)
        layout.addWidget(group)

        top = QHBoxLayout()
        add = QPushButton("＋ Προσθήκη EA (.ex5 ή .mq5)")
        add.clicked.connect(self.add_eas)
        setb = QPushButton("Αρχείο .set για το επιλεγμένο")
        setb.setObjectName("secondary")
        setb.clicked.connect(self.pick_set)
        comp = QPushButton("Έλεγχος μεταγλώττισης (.mq5)")
        comp.setObjectName("secondary")
        comp.setToolTip("Μεταγλωττίζει τα .mq5 της λίστας με το MetaEditor και δείχνει σφάλματα και προειδοποιήσεις, χωρίς να τρέξει τεστ. "
                        "Αν δεν επιλέξεις γραμμή, ελέγχονται όλα τα .mq5. Το .ex5 που βγαίνει αποθηκεύεται δίπλα στο .mq5.")
        comp.clicked.connect(self.compile_selected)
        self.compile_btn = comp
        rem = QPushButton("Αφαίρεση επιλεγμένου")
        rem.setObjectName("secondary")
        rem.clicked.connect(self.remove_ea)
        for b in (add, setb, comp, rem):
            top.addWidget(b)
        top.addStretch()
        layout.addLayout(top)

        self.queue = QTableWidget(0, 3)
        self.queue.setHorizontalHeaderLabels(["EA", "Αρχείο .set (προαιρετικό)", "Κατάσταση"])
        style_table(self.queue)
        self.queue.setTextElideMode(Qt.ElideMiddle)
        qh = self.queue.horizontalHeader()
        qh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        qh.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        qh.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        self.queue.setColumnWidth(1, 230)
        self.queue.setColumnWidth(2, 380)
        qh.setStretchLastSection(False)
        self.queue.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.queue.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        layout.addWidget(self.queue)

        bottom = QHBoxLayout()
        self.start_btn = QPushButton("▶  ΕΚΚΙΝΗΣΗ ΟΛΩΝ")
        self.start_btn.clicked.connect(self.start_queue)
        self.stop_btn = QPushButton("■  Στοπ")
        self.stop_btn.setObjectName("secondary")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_queue)
        bottom.addWidget(self.start_btn)
        bottom.addWidget(self.stop_btn)
        bottom.addStretch()
        layout.addLayout(bottom)
        note = QLabel("Αν τρέχεις τεστ στο κανονικό σου MT5, κλείσε το πριν την εκκίνηση. Η εφαρμογή το ανοίγει μόνη της και το κλείνει στο τέλος. "
                      "Για να μένει το κανονικό MT5 ανοιχτό, φτιάξε αντίγραφο για τεστ στην καρτέλα MT5 Terminals και διάλεξε το αντίγραφο εδώ. "
                      "Το MT5 πρέπει να έχει ήδη συνδεθεί στον λογαριασμό σου μία φορά.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#9aabba;")
        layout.addWidget(note)
        self.tabs.addTab(w, "Νέα δοκιμή")

    def add_eas(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Διάλεξε EA", "", "MT5 Expert Advisors (*.ex5 *.mq5)")
        for p in paths:
            r = self.queue.rowCount()
            self.queue.insertRow(r)
            self.queue.setItem(r, 0, QTableWidgetItem(p))
            self.queue.setItem(r, 1, QTableWidgetItem(""))
            self.queue.setItem(r, 2, QTableWidgetItem("Στην ουρά"))

    def compile_selected(self):
        if self._busy():
            return
        terminal = self.terminal_combo.currentData()
        if not terminal:
            QMessageBox.warning(self, "Χωρίς MT5", "Πρόσθεσε πρώτα ένα MT5 από την καρτέλα MT5 Terminals.")
            return
        r = self.queue.currentRow()
        rows = [r] if r >= 0 else range(self.queue.rowCount())
        jobs = [(i, self.queue.item(i, 0).text()) for i in rows if self.queue.item(i, 0).text().lower().endswith(".mq5")]
        if not jobs:
            QMessageBox.information(self, "Μεταγλώττιση", "Δεν υπάρχει αρχείο .mq5 στη λίστα. Τα .ex5 είναι ήδη μεταγλωττισμένα.")
            return
        self.compile_btn.setEnabled(False)
        for i, _p in jobs:
            self.queue.item(i, 2).setText("Μεταγλώττιση...")
        self.compile_worker = CompileWorker(jobs, terminal)
        self.compile_worker.done.connect(self._compile_done)
        self.compile_worker.finished.connect(lambda: self.compile_btn.setEnabled(True))
        self.compile_worker.start()

    def _compile_done(self, row, res):
        item = self.queue.item(row, 2)
        name = Path(self.queue.item(row, 0).text()).name
        if res["ok"]:
            w = res.get("warnings")
            msg = "Μεταγλώττιση OK" + (f" ({w} προειδοποιήσεις)" if w else "")
            if res.get("ex5_copy"):
                msg += f". Το .ex5 αποθηκεύτηκε: {res['ex5_copy']}"
            item.setText(msg)
            self.log.appendPlainText(f"{name}: {msg}")
        else:
            item.setText("Η μεταγλώττιση απέτυχε. Δες το Log.")
            self.log.appendPlainText(f"{name}: η μεταγλώττιση απέτυχε.\n{res['text'][-1800:]}")
            QMessageBox.warning(self, f"Μεταγλώττιση: {name}", res["text"][-1500:] or "Άγνωστο σφάλμα.")

    def pick_set(self):
        r = self.queue.currentRow()
        if r < 0:
            QMessageBox.information(self, "Επιλογή", "Διάλεξε πρώτα ένα EA από τη λίστα.")
            return
        p, _ = QFileDialog.getOpenFileName(self, "Διάλεξε αρχείο .set", "", "Set files (*.set)")
        if p:
            self.queue.item(r, 1).setText(p)

    def remove_ea(self):
        r = self.queue.currentRow()
        if r >= 0 and not self.worker:
            self.queue.removeRow(r)

    def _settings(self):
        return {
            "symbol": self.symbol.currentText().strip(),
            "timeframe": self.tf.currentText(),
            "date_from": self.date_from.date().toString("yyyy-MM-dd"),
            "date_to": self.date_to.date().toString("yyyy-MM-dd"),
            "deposit": self.deposit.value(),
            "currency": self.currency.currentText(),
            "leverage": self.leverage.currentText(),
            "model": self.model.currentData(),
            "keep_open": self.keep_open.isChecked(),
        }

    def _periods(self, s):
        """Λίστα (ετικέτα, από, έως). Πάντα η πλήρης περίοδος. Με την επιλογή του έτους προστίθεται ένα τεστ ανά έτος."""
        full = [("όλη η περίοδος", s["date_from"], s["date_to"])]
        if not self.split_years.isChecked():
            return full
        d0 = date.fromisoformat(s["date_from"])
        d1 = date.fromisoformat(s["date_to"])
        if d0.year == d1.year:
            return full
        out = list(full)
        for y in range(d0.year, d1.year + 1):
            a = max(d0, date(y, 1, 1))
            b = min(d1, date(y, 12, 31))
            if (b - a).days >= 30:
                out.append((str(y), a.isoformat(), b.isoformat()))
        return out

    def _busy(self):
        if self.worker or self.opt_worker:
            QMessageBox.information(self, "Τρέχει ήδη κάτι", "Περίμενε να τελειώσει το τρέχον τεστ ή optimization, ή πάτα Στοπ.")
            return True
        return False

    def start_queue(self):
        if self._busy():
            return
        terminal = self.terminal_combo.currentData()
        if not terminal:
            QMessageBox.warning(self, "Χωρίς MT5", "Πρόσθεσε πρώτα ένα MT5 από την καρτέλα MT5 Terminals.")
            return
        if self.queue.rowCount() == 0:
            QMessageBox.warning(self, "Άδεια ουρά", "Πρόσθεσε τουλάχιστον ένα EA.")
            return
        s = self._settings()
        if not s["symbol"]:
            QMessageBox.warning(self, "Σύμβολο", "Γράψε το σύμβολο.")
            return
        if self.date_from.date() >= self.date_to.date():
            QMessageBox.warning(self, "Ημερομηνίες", "Η αρχή πρέπει να είναι πριν το τέλος.")
            return
        self.cfg["settings"] = s
        self.cfg["selected_terminal"] = terminal
        save_config(self.cfg)
        tinfo = next((t for t in self.cfg["terminals"] if t["path"] == terminal), {"name": ""})
        periods = self._periods(s)
        items = []
        for r in range(self.queue.rowCount()):
            ea = self.queue.item(r, 0).text()
            setf = self.queue.item(r, 1).text().strip() or None
            if not Path(ea).is_file():
                self.queue.item(r, 2).setText("Το αρχείο λείπει")
                continue
            for label, d_from, d_to in periods:
                run_id = add_run({
                    "created_at": datetime.now().isoformat(timespec="seconds"),
                    "terminal_name": tinfo["name"], "terminal_path": terminal, "ea_name": Path(ea).name,
                    "symbol": s["symbol"], "timeframe": s["timeframe"], "date_from": d_from,
                    "date_to": d_to, "status": "Στην ουρά"})
                items.append((r, run_id, ea, setf, dict(s, date_from=d_from, date_to=d_to), label))
            self.queue.item(r, 2).setText("Στην ουρά")
        if not items:
            return
        base = {"terminal": terminal, "settings": s, "rules": self.cfg["rules"], "ea_style": self.cfg.get("ea_style", 0)}
        self.worker = QueueWorker(items, base)
        self.worker.status.connect(lambda r, t: self.queue.item(r, 2).setText(t))
        self.worker.message.connect(lambda m: self.log.appendPlainText(m))
        self.worker.job_finished.connect(self.on_job_finished)
        self.worker.all_done.connect(self.on_all_done)
        self.worker.finished.connect(self._worker_cleanup)
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.log.appendPlainText(f"Ξεκίνησε η ουρά με {len(items)} τεστ.")
        self.worker.start()

    def stop_queue(self):
        if self.worker:
            self.worker.cancel()
            self.log.appendPlainText("Στοπ ζητήθηκε. Το τρέχον τεστ σταματά.")

    def on_job_finished(self, row, run_id, result):
        update_run(run_id, status=result["status"], report_path=result.get("report_path", ""),
                   ini_path=result.get("ini_path", ""), log=result.get("log", ""),
                   verdict=result.get("verdict", ""),
                   metrics_json=json.dumps(result["metrics"], ensure_ascii=False) if result.get("metrics") else "")
        if result["status"] == "Ολοκληρώθηκε" and result.get("ea_style") != self.cfg.get("ea_style"):
            self.cfg["ea_style"] = result["ea_style"]
            save_config(self.cfg)
        self.log.appendPlainText(f"{self.queue.item(row, 0).text()}: {result['status']}"
                                 + (f" · {result['verdict']}" if result.get("verdict") else "")
                                 + (f"\n{result['log']}" if result.get("log") and result["status"] != "Ολοκληρώθηκε" else ""))
        self.refresh_results()

    def on_all_done(self):
        self.stop_btn.setEnabled(False)
        self.log.appendPlainText("Η ουρά τελείωσε. Δες την καρτέλα Αποτελέσματα.")
        self.tabs.setCurrentIndex(1)

    def _worker_cleanup(self):
        # Το νήμα έχει σταματήσει πλήρως. Μόνο τώρα είναι ασφαλές να ελευθερωθεί.
        self.worker = None
        self.start_btn.setEnabled(True)

    # ---------- Καρτέλα: Αποτελέσματα ----------
    def _build_results_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        top = QHBoxLayout()
        b1 = QPushButton("Ανάλυση αναφοράς .htm...")
        b1.clicked.connect(self.analyze_file)
        b2 = QPushButton("Άνοιγμα αναφοράς MT5")
        b2.setObjectName("secondary")
        b2.clicked.connect(self.open_report)
        b3 = QPushButton("Εξαγωγή σε .md")
        b3.setObjectName("secondary")
        b3.clicked.connect(self.export_md)
        b4 = QPushButton("Ανανέωση")
        b4.setObjectName("secondary")
        b4.clicked.connect(self.refresh_results)
        b5 = QPushButton("Διαγραφή επιλεγμένων")
        b5.setObjectName("secondary")
        b5.clicked.connect(self.delete_selected)
        b6 = QPushButton("Καθαρισμός αποτυχημένων")
        b6.setObjectName("secondary")
        b6.clicked.connect(self.delete_failed)
        b7 = QPushButton("Προσθήκη equity (.csv)...")
        b7.setObjectName("secondary")
        b7.setToolTip("Πρόσθεσε το αρχείο γραφήματος του tester για να μετρηθεί το ημερήσιο όριο με πραγματικό equity.")
        b7.clicked.connect(self.add_equity)
        for b in (b1, b7, b2, b3, b4, b5, b6):
            top.addWidget(b)
        top.addStretch()
        layout.addLayout(top)
        self.results = QTableWidget(0, 11)
        self.results.setHorizontalHeaderLabels(["ID", "Ημερομηνία", "EA", "Σύμβολο", "Περίοδος", "Απόφαση", "Καθαρό κέρδος",
                                                "Profit factor", "Συναλλαγές", "Max DD balance", "Κατάσταση"])
        style_table(self.results)
        self.results.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.results.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.results.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.results.itemSelectionChanged.connect(self.show_details)
        layout.addWidget(self.results, 3)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setPlaceholderText("Διάλεξε μια γραμμή για να δεις αναλυτικά τους ελέγχους.")
        layout.addWidget(self.details, 2)
        self.tabs.addTab(w, "Αποτελέσματα")

    def refresh_results(self):
        rows = list_runs()
        self._rows = rows
        self.results.setRowCount(len(rows))
        for r, run in enumerate(rows):
            m = {}
            if run.get("metrics_json"):
                try:
                    m = json.loads(run["metrics_json"])
                except Exception:
                    m = {}
            good = m and "error" not in m
            period = f"{run['date_from']} έως {run['date_to']}" if run.get("date_from") else ""
            vals = [run["id"], run["created_at"].replace("T", " "), run["ea_name"],
                    f"{run['symbol']} {run['timeframe']}", period, run.get("verdict") or "",
                    f"{m['net_profit']} ({m['net_profit_pct']}%)" if good else "",
                    m["profit_factor"] if good else "", m["trades"] if good else "",
                    f"{m['balance_dd_abs']} ({m['balance_dd_pct']}%)" if good else "", run["status"]]
            for c, v in enumerate(vals):
                item = QTableWidgetItem("" if v is None else str(v))
                if c == 5 and v in VERDICT_COLORS:
                    item.setForeground(QColor(VERDICT_COLORS[v]))
                    f = item.font(); f.setBold(True); item.setFont(f)
                if c in (0, 6, 7, 8, 9):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.results.setItem(r, c, item)
        fit_columns(self.results, stretch_col=10)

    def _selected_run(self):
        r = self.results.currentRow()
        if r < 0 or r >= len(getattr(self, "_rows", [])):
            return None
        return self._rows[r]

    def show_details(self):
        run = self._selected_run()
        if not run:
            return
        lines = [f"{run['ea_name']} · {run['symbol']} {run['timeframe']} · {run['date_from']} έως {run['date_to']}",
                 f"Κατάσταση: {run['status']}"]
        if run.get("log"):
            lines += ["", run["log"]]
        if run.get("metrics_json"):
            m = json.loads(run["metrics_json"])
            if "checks" in m:
                lines += ["", f"ΑΠΟΦΑΣΗ: {m['verdict']}", ""]
                for c in m["checks"]:
                    lines.append(f"[{c['status']}] {c['name']}: {c['text']}")
                lines += ["", f"Κέρδος: {m['net_profit']} ({m['net_profit_pct']}%) · Profit factor: {m['profit_factor']} · "
                              f"Συναλλαγές: {m['trades']} · Win rate: {m['win_rate']}%",
                          f"Μέσο κέρδος: {m['avg_win']} · Μέση ζημιά: {m['avg_loss']} · Μεγαλύτερη σειρά ζημιών: {m['longest_losing_streak']}",
                          f"Buy: {m['buys']} · Sell: {m['sells']} · Ποιότητα ιστορικού: {m['history_quality']}",
                          f"Max equity drawdown από την κορυφή: {m['report_equity_dd_abs']} ({m['report_equity_dd_pct']}%) · "
                          f"Προμήθειες: {m['commission_total']} · Swap: {m['swap_total']}",
                          "Κέρδος ανά μήνα: " + ", ".join(f"{k}: {v}" for k, v in m["months"].items()),
                          ] + render_extra(m) + ["", "Υπενθύμιση: ένα καλό backtest δεν εγγυάται μελλοντικό κέρδος."]
            elif "error" in m:
                lines += ["", m["error"]]
        self.details.setPlainText("\n".join(lines))

    def analyze_file(self):
        p, _ = QFileDialog.getOpenFileName(self, "Διάλεξε αναφορά MT5", "", "Αναφορά (*.htm *.html)")
        if not p:
            return
        eq_path = None
        if QMessageBox.question(self, "Equity",
                                "Έχεις και το αρχείο equity από το tab Γράφημα του tester για αυτή την αναφορά;\n"
                                "Με αυτό μετράται το ημερήσιο όριο με πραγματικό equity. Αν όχι, πάτα Όχι.") == QMessageBox.StandardButton.Yes:
            eq_path, _ = QFileDialog.getOpenFileName(self, "Διάλεξε αρχείο equity", "", "Αρχείο equity (*.csv *.txt)")
            eq_path = eq_path or None
        try:
            metrics, meta = analyze_existing(p, self.cfg["rules"], eq_path)
        except Exception as e:
            QMessageBox.critical(self, "Σφάλμα ανάγνωσης", str(e))
            return
        name = meta.get("expert") or Path(p).stem
        run_id = add_run({
            "created_at": datetime.now().isoformat(timespec="seconds"), "terminal_name": "(έτοιμη αναφορά)",
            "terminal_path": "", "ea_name": name, "symbol": meta.get("symbol", ""), "timeframe": meta.get("period", ""),
            "status": "Ολοκληρώθηκε" if "error" not in metrics else "Χωρίς συναλλαγές", "report_path": p,
            "verdict": metrics.get("verdict", ""), "metrics_json": json.dumps(metrics, ensure_ascii=False),
            "log": metrics.get("error", "")})
        self.refresh_results()
        self.log.appendPlainText(f"Αναλύθηκε η αναφορά {Path(p).name} (#{run_id}).")

    def add_equity(self):
        run = self._selected_run()
        if not run or not run.get("report_path") or not Path(run["report_path"]).exists():
            QMessageBox.information(self, "Equity", "Διάλεξε πρώτα ένα τεστ που έχει αρχείο αναφοράς.")
            return
        p, _ = QFileDialog.getOpenFileName(self, "Διάλεξε αρχείο equity (από το tab Γράφημα του tester)", "",
                                           "Αρχείο equity (*.csv *.txt)")
        if not p:
            return
        try:
            metrics, _meta = analyze_existing(run["report_path"], self.cfg["rules"], p)
        except Exception as e:
            QMessageBox.critical(self, "Σφάλμα ανάγνωσης", str(e))
            return
        eq = metrics.get("equity")
        if eq and "error" in eq:
            QMessageBox.warning(self, "Equity", eq["error"])
            return
        update_run(run["id"], verdict=metrics.get("verdict", ""), metrics_json=json.dumps(metrics, ensure_ascii=False))
        self.refresh_results()
        self.log.appendPlainText(f"Προστέθηκε equity στο τεστ #{run['id']}. Απόφαση: {metrics.get('verdict', '')}.")

    def open_report(self):
        run = self._selected_run()
        if run and run.get("report_path") and Path(run["report_path"]).exists():
            if hasattr(os, "startfile"):
                os.startfile(run["report_path"])
            else:
                QMessageBox.information(self, "Αναφορά", run["report_path"])
        else:
            QMessageBox.information(self, "Αναφορά", "Δεν υπάρχει αρχείο αναφοράς για αυτή τη γραμμή.")

    @staticmethod
    def _job_dir_of(run):
        """Φάκελος αρχείων του τεστ. Μόνο μέσα στον φάκελο jobs της εφαρμογής. Ποτέ αρχεία του χρήστη."""
        for key in ("report_path", "ini_path"):
            p = run.get(key)
            if p:
                d = Path(p).resolve().parent
                if d.parent == JOBS_DIR.resolve():
                    return d
        return None

    def delete_runs(self, run_ids):
        for rid in run_ids:
            run = get_run(rid)
            if not run:
                continue
            d = self._job_dir_of(run)
            if d:
                shutil.rmtree(d, ignore_errors=True)
            delete_run(rid)
        self.details.clear()
        self.refresh_results()

    def delete_selected(self):
        if self.worker:
            QMessageBox.information(self, "Ουρά σε εξέλιξη", "Περίμενε να τελειώσει η ουρά ή πάτα Στοπ.")
            return
        rows = sorted({i.row() for i in self.results.selectedIndexes()})
        ids = [self._rows[r]["id"] for r in rows if r < len(self._rows)]
        if not ids:
            QMessageBox.information(self, "Διαγραφή", "Διάλεξε πρώτα μία ή περισσότερες γραμμές.")
            return
        if QMessageBox.question(self, "Διαγραφή", f"Να διαγραφούν {len(ids)} τεστ; Σβήνονται και τα αρχεία τους "
                                "από τον φάκελο της εφαρμογής. Τα δικά σου αρχεία δεν αγγίζονται.") == QMessageBox.StandardButton.Yes:
            self.delete_runs(ids)
            self.log.appendPlainText(f"Διαγράφηκαν {len(ids)} τεστ.")

    def delete_failed(self):
        if self.worker:
            QMessageBox.information(self, "Ουρά σε εξέλιξη", "Περίμενε να τελειώσει η ουρά ή πάτα Στοπ.")
            return
        ids = [r["id"] for r in self._rows if r["status"] != "Ολοκληρώθηκε"]
        if not ids:
            QMessageBox.information(self, "Καθαρισμός", "Δεν υπάρχουν αποτυχημένα τεστ.")
            return
        if QMessageBox.question(self, "Καθαρισμός", f"Να διαγραφούν {len(ids)} τεστ που δεν ολοκληρώθηκαν;"
                                ) == QMessageBox.StandardButton.Yes:
            self.delete_runs(ids)
            self.log.appendPlainText(f"Διαγράφηκαν {len(ids)} αποτυχημένα τεστ.")

    def export_md(self):
        runs = []
        for run in self._rows:
            if run.get("metrics_json"):
                m = json.loads(run["metrics_json"])
                if "checks" in m:
                    runs.append(dict(run, metrics=m))
        if not runs:
            QMessageBox.information(self, "Εξαγωγή", "Δεν υπάρχουν αποτελέσματα για εξαγωγή.")
            return
        p, _ = QFileDialog.getSaveFileName(self, "Αποθήκευση", "EA_comparison.md", "Markdown (*.md)")
        if p:
            Path(p).write_text(render_markdown(runs), encoding="utf-8")
            self.log.appendPlainText(f"Αποθηκεύτηκε: {p}")

    # ---------- Καρτέλα: MT5 Terminals ----------
    # ---------- Καρτέλα: Optimizer ----------
    def _build_optimizer_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        intro = QLabel("Το MT5 δοκιμάζει πολλούς συνδυασμούς παραμέτρων στην περίοδο Α. Η εφαρμογή κρατά τους καλύτερους "
                       "και τους ελέγχει μετά στην περίοδο Β, που το optimization δεν την είδε ποτέ (out of sample). "
                       "Οι ρυθμίσεις συμβόλου, timeframe, κεφαλαίου και ημερομηνιών έρχονται από την καρτέλα Νέα δοκιμή.")
        intro.setWordWrap(True)
        intro.setStyleSheet("color:#9aabba;")
        layout.addWidget(intro)

        group = QGroupBox("Ρυθμίσεις optimization")
        form = QFormLayout(group)
        self.opt_ea = QLineEdit()
        self.opt_ea.setPlaceholderText("Διάλεξε το EA (.ex5 ή .mq5)")
        b1 = QPushButton("Διάλεξε EA")
        b1.setObjectName("secondary")
        b1.clicked.connect(self.opt_pick_ea)
        r1 = QHBoxLayout()
        r1.addWidget(self.opt_ea)
        r1.addWidget(b1)
        w1 = QWidget()
        w1.setLayout(r1)
        self.opt_set = QLineEdit()
        self.opt_set.setPlaceholderText("Αρχείο .set που έχει τικ στο Optimization και εύρη (Start, Step, Stop)")
        self.opt_set.setReadOnly(True)
        b2 = QPushButton("Διάλεξε .set")
        b2.setObjectName("secondary")
        b2.clicked.connect(self.opt_pick_set)
        b3 = QPushButton("Φτιάξε .set από το EA")
        b3.setToolTip("Δεν έχεις .set; Η εφαρμογή διαβάζει τις παραμέτρους από το αρχείο .mq5 του EA και σε αφήνει να διαλέξεις ποιες θα δοκιμαστούν.")
        b3.clicked.connect(self.opt_make_set)
        r2 = QHBoxLayout()
        r2.addWidget(self.opt_set)
        r2.addWidget(b2)
        r2.addWidget(b3)
        w2 = QWidget()
        w2.setLayout(r2)
        form.addRow("EA", w1)
        form.addRow("Αρχείο .set με εύρη", w2)
        self.opt_summary = QLabel("")
        self.opt_summary.setWordWrap(True)
        form.addRow("", self.opt_summary)
        self.range_table = QTableWidget(0, 6)
        self.range_table.setHorizontalHeaderLabels(["Παράμετρος", "Τιμή", "Από", "Βήμα", "Έως", "Βελτιστοποίηση"])
        style_table(self.range_table, row_height=26)
        self.range_table.setFixedHeight(140)
        self.range_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        form.addRow("", self.range_table)

        self.opt_split = QDateEdit()
        self.opt_split.setCalendarPopup(True)
        self.opt_split.setDisplayFormat("yyyy-MM-dd")
        sbtn = QPushButton("Πρότεινε ημερομηνία")
        sbtn.setObjectName("secondary")
        sbtn.setToolTip("Αν η περίοδος περνά σε νέο έτος, ο έλεγχος ξεκινά την 1η Ιανουαρίου του τελευταίου έτους. "
                        "Αλλιώς κρατά το πρώτο 70% για optimization.")
        sbtn.clicked.connect(self.opt_suggest_split)
        self.opt_split.dateChanged.connect(lambda _d: self.opt_update_periods())
        self.date_from.dateChanged.connect(lambda _d: self.opt_update_periods())
        self.date_to.dateChanged.connect(lambda _d: self.opt_update_periods())
        r3 = QHBoxLayout()
        r3.addWidget(self.opt_split)
        r3.addWidget(sbtn)
        r3.addStretch()
        w3 = QWidget()
        w3.setLayout(r3)
        form.addRow("Ο έλεγχος (περίοδος Β) ξεκινά", w3)
        self.opt_periods = QLabel("")
        self.opt_periods.setWordWrap(True)
        form.addRow("", self.opt_periods)

        self.opt_keep = QCheckBox("Άφησε το MT5 ανοιχτό όταν τελειώσει (προτείνεται)")
        self.opt_keep.setChecked(True)
        self.opt_keep.setToolTip("Το MT5 συχνά γράφει άδειο αρχείο αποτελεσμάτων όταν το optimization ξεκινά από εξωτερικό πρόγραμμα. "
                                 "Αν μείνει ανοιχτό, εξάγεις τα αποτελέσματα με το χέρι (Export to XML) και τα φορτώνεις εδώ.")
        form.addRow("", self.opt_keep)
        self.opt_mode = QComboBox()
        self.opt_mode.addItem("Genetic (γρήγορο, προτείνεται)", 2)
        self.opt_mode.addItem("Πλήρες (δοκιμάζει όλους τους συνδυασμούς)", 1)
        self.opt_rank = QComboBox()
        self.opt_rank.addItem("NLF: φίλτρα κανόνων και κέρδος ÷ drawdown", "nlf")
        self.opt_rank.addItem("Μόνο κέρδος", "profit")
        self.opt_rank.currentIndexChanged.connect(lambda _i: self.opt_rerank())
        self.opt_top = QSpinBox()
        self.opt_top.setRange(1, 20)
        self.opt_top.setValue(5)
        self.opt_top.valueChanged.connect(lambda _v: self.opt_rerank())
        form.addRow("Τρόπος", self.opt_mode)
        form.addRow("Κατάταξη", self.opt_rank)
        form.addRow("Πόσους να ελέγξω στο out of sample", self.opt_top)
        layout.addWidget(group)

        bar = QHBoxLayout()
        self.opt_start_btn = QPushButton("▶  Ξεκίνα optimization")
        self.opt_start_btn.clicked.connect(self.opt_start)
        self.opt_stop_btn = QPushButton("■  Στοπ")
        self.opt_stop_btn.setObjectName("secondary")
        self.opt_stop_btn.setEnabled(False)
        self.opt_stop_btn.clicked.connect(self.opt_stop)
        self.opt_import_btn = QPushButton("Εισαγωγή αποτελεσμάτων .xml")
        self.opt_import_btn.setObjectName("secondary")
        self.opt_import_btn.setToolTip("Αν το MT5 δεν έγραψε μόνο του το αρχείο, εξήγαγέ το από το MT5 "
                                       "(Optimization Results, δεξί κλικ, Export to XML) και διάλεξέ το εδώ.")
        self.opt_import_btn.clicked.connect(self.opt_import)
        self.opt_oos_btn = QPushButton("Έλεγξε τους καλύτερους στο out of sample")
        self.opt_oos_btn.setEnabled(False)
        self.opt_oos_btn.clicked.connect(self.opt_run_oos)
        for b in (self.opt_start_btn, self.opt_stop_btn, self.opt_import_btn, self.opt_oos_btn):
            bar.addWidget(b)
        bar.addStretch()
        layout.addLayout(bar)

        self.opt_table = QTableWidget(0, 8)
        self.opt_table.setHorizontalHeaderLabels(["#", "Κέρδος", "Profit factor", "DD %", "Συναλλαγές", "Παράμετροι", "Βαθμός", "Έλεγχος Β"])
        style_table(self.opt_table)
        self.opt_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.opt_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.opt_table.setTextElideMode(Qt.ElideMiddle)
        self.opt_table.setMinimumHeight(240)
        layout.addWidget(self.opt_table)
        self.opt_status = QLabel("Δεν υπάρχουν αποτελέσματα ακόμα.")
        self.opt_status.setWordWrap(True)
        self.opt_status.setStyleSheet("color:#9aabba;")
        layout.addWidget(self.opt_status)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(w)
        self.tabs.addTab(scroll, "Optimizer")
        self.opt_suggest_split()

    def opt_pick_ea(self):
        p, _ = QFileDialog.getOpenFileName(self, "Διάλεξε EA", "", "MT5 Expert Advisors (*.ex5 *.mq5)")
        if p:
            self.opt_ea.setText(p)

    def opt_pick_set(self):
        p, _ = QFileDialog.getOpenFileName(self, "Διάλεξε αρχείο .set", "", "Set files (*.set)")
        if p:
            self.opt_load_set(p)

    def opt_make_set(self):
        ea = self.opt_ea.text().strip()
        mq5 = ""
        if ea.lower().endswith(".mq5") and Path(ea).is_file():
            mq5 = ea
        elif ea:
            cand = Path(ea).with_suffix(".mq5")
            if cand.is_file():
                mq5 = str(cand)
        if not mq5:
            QMessageBox.information(self, "Χρειάζεται το .mq5",
                                    "Για να διαβάσω τις παραμέτρους χρειάζομαι το αρχείο πηγαίου κώδικα του EA (.mq5). "
                                    "Διάλεξέ το στο επόμενο παράθυρο.")
            mq5, _ = QFileDialog.getOpenFileName(self, "Διάλεξε το .mq5 του EA", "", "MQL5 source (*.mq5)")
            if not mq5:
                return
        try:
            items = opt.parse_mq5_inputs(mq5)
        except Exception as e:
            QMessageBox.warning(self, "Αρχείο .mq5", f"Δεν μπόρεσα να διαβάσω το αρχείο: {e}")
            return
        if not items:
            QMessageBox.warning(self, "Χωρίς παραμέτρους", "Δεν βρήκα παραμέτρους input σε αυτό το αρχείο.")
            return
        dlg = SetEditor(items, Path(mq5).name, self)
        if dlg.exec() and dlg.saved_path:
            self.opt_load_set(dlg.saved_path)
            self.log.appendPlainText(f"Φτιάχτηκε το .set: {dlg.saved_path}")

    def opt_load_set(self, path):
        try:
            ranges = opt.parse_set_ranges(path)
        except Exception as e:
            QMessageBox.warning(self, "Αρχείο .set", f"Δεν μπόρεσα να διαβάσω το αρχείο: {e}")
            return
        self.opt_set.setText(str(path))
        self.opt_ranges = ranges
        self.range_table.setRowCount(0)
        for r in ranges:
            i = self.range_table.rowCount()
            self.range_table.insertRow(i)
            vals = [r["name"], r.get("value", ""), r.get("start", "") if r["optimize"] else "",
                    r.get("step", "") if r["optimize"] else "", r.get("stop", "") if r["optimize"] else "",
                    "ναι" if r["optimize"] else "όχι"]
            for c, v in enumerate(vals):
                self.range_table.setItem(i, c, QTableWidgetItem(str(v)))
        self.range_table.resizeColumnsToContents()
        n = opt.count_combinations(ranges)
        k = sum(1 for r in ranges if r["optimize"])
        if n is None:
            self.opt_summary.setText(f"{k} παράμετροι προς βελτιστοποίηση. Δεν μπόρεσα να μετρήσω τους συνδυασμούς, έλεγξε τα εύρη στο .set.")
            self.opt_summary.setStyleSheet("color:#f2c94c;")
        elif k == 0:
            self.opt_summary.setText("Καμία παράμετρος δεν έχει τικ στο Optimization. Άνοιξε το .set στο MT5, βάλε τικ και εύρη, και σώσε το ξανά.")
            self.opt_summary.setStyleSheet("color:#eb5757;")
        else:
            warn = " Πάρα πολλοί συνδυασμοί για πλήρες optimization, χρησιμοποίησε Genetic." if n > 200000 else ""
            self.opt_summary.setText(f"{k} παράμετροι προς βελτιστοποίηση, {n:,} συνδυασμοί συνολικά.{warn}".replace(",", "."))
            self.opt_summary.setStyleSheet("color:#79d3c3;")

    def opt_suggest_split(self):
        d0 = self.date_from.date().toPython()
        d1 = self.date_to.date().toPython()
        if d1 > d0:
            d = opt.default_split(d0, d1)
            self.opt_split.setDate(QDate(d.year, d.month, d.day))
        self.opt_update_periods()

    def opt_periods_value(self):
        d0 = self.date_from.date().toPython()
        d1 = self.date_to.date().toPython()
        sp = self.opt_split.date().toPython()
        return opt.split_periods(d0, d1, sp)

    def opt_update_periods(self):
        try:
            a, b = self.opt_periods_value()
        except ValueError as e:
            self.opt_periods.setText(str(e))
            self.opt_periods.setStyleSheet("color:#eb5757;")
            return
        da, db = (a[1] - a[0]).days, (b[1] - b[0]).days
        self.opt_periods.setText(f"Περίοδος Α (optimization): {a[0]} έως {a[1]} ({da} ημέρες).   "
                                 f"Περίοδος Β (έλεγχος): {b[0]} έως {b[1]} ({db} ημέρες).")
        warn = da < 120 or db < 45
        self.opt_periods.setStyleSheet("color:#f2c94c;" if warn else "color:#79d3c3;")
        if warn:
            self.opt_periods.setText(self.opt_periods.text() + "  Πολύ μικρή περίοδος. Τα αποτελέσματα θα είναι αναξιόπιστα.")

    def _opt_min_trades(self, a, d0, d1):
        total = max((d1 - d0).days, 1)
        return max(20, round(float(self.cfg["rules"].get("min_trades", 200)) * (a[1] - a[0]).days / total))

    def opt_start(self):
        if self._busy():
            return
        terminal = self.terminal_combo.currentData()
        if not terminal:
            QMessageBox.warning(self, "Χωρίς MT5", "Πρόσθεσε πρώτα ένα MT5 από την καρτέλα MT5 Terminals.")
            return
        ea = self.opt_ea.text().strip()
        if not ea or not Path(ea).is_file():
            QMessageBox.warning(self, "EA", "Διάλεξε ένα EA.")
            return
        setf = self.opt_set.text().strip()
        if not setf or not Path(setf).is_file() or not any(r["optimize"] for r in self.opt_ranges):
            QMessageBox.warning(self, "Αρχείο .set", "Διάλεξε αρχείο .set που έχει παραμέτρους με τικ στο Optimization.")
            return
        try:
            a, b = self.opt_periods_value()
        except ValueError as e:
            QMessageBox.warning(self, "Ημερομηνίες", str(e))
            return
        s = self._settings()
        if not s["symbol"]:
            QMessageBox.warning(self, "Σύμβολο", "Γράψε το σύμβολο στην καρτέλα Νέα δοκιμή.")
            return
        self.cfg["settings"] = s
        self.cfg["selected_terminal"] = terminal
        save_config(self.cfg)
        crit = opt.CRITERION_RECOVERY if self.opt_rank.currentData() == "nlf" else opt.CRITERION_BALANCE_MAX
        so = dict(s, date_from=a[0].isoformat(), date_to=a[1].isoformat(), optimization=self.opt_mode.currentData(),
                  criterion=crit)
        job = {"terminal": terminal, "ea": ea, "set_file": setf, "settings": so, "rules": self.cfg["rules"],
               "ea_style": self.cfg.get("ea_style", 0), "keep_open": self.opt_keep.isChecked()}
        self.opt_worker = OptWorker(job)
        self.opt_worker.message.connect(lambda m: self.log.appendPlainText(m))
        self.opt_worker.done.connect(self.opt_done)
        self.opt_worker.finished.connect(self._opt_cleanup)
        self.opt_start_btn.setEnabled(False)
        self.opt_stop_btn.setEnabled(True)
        self.opt_status.setText("Το optimization τρέχει στο MT5. Μπορεί να πάρει ώρες. Μην το κλείσεις.")
        self.log.appendPlainText(f"Ξεκίνησε optimization στην περίοδο Α ({a[0]} έως {a[1]}).")
        self.opt_worker.start()

    def opt_stop(self):
        if self.opt_worker:
            self.opt_worker.cancel()
            self.log.appendPlainText("Στοπ ζητήθηκε για το optimization.")

    def _opt_cleanup(self):
        self.opt_worker = None
        self.opt_start_btn.setEnabled(True)
        self.opt_stop_btn.setEnabled(False)

    def opt_done(self, res):
        if res.get("ea_style") is not None and res["status"] == "Ολοκληρώθηκε" and res["ea_style"] != self.cfg.get("ea_style"):
            self.cfg["ea_style"] = res["ea_style"]
            save_config(self.cfg)
        if res["status"] != "Ολοκληρώθηκε":
            self.opt_status.setText(f"{res['status']}. {res.get('log', '')}")
            self.log.appendPlainText(f"Optimization: {res['status']}\n{res.get('log', '')}")
            if res["status"] == "Χρειάζεται εξαγωγή":
                QMessageBox.information(self, "Εξαγωγή αποτελεσμάτων", res.get("log", ""))
            return
        self.opt_set_passes(res["passes"], res.get("info", {}))
        self.log.appendPlainText(f"Optimization τελείωσε. {len(res['passes'])} περάσματα.")

    def opt_import(self):
        p, _ = QFileDialog.getOpenFileName(self, "Διάλεξε το XML του optimization", "", "XML (*.xml)")
        if not p:
            return
        try:
            passes, info = opt.parse_opt_xml(p)
        except Exception as e:
            QMessageBox.warning(self, "Αρχείο XML", str(e))
            return
        self.opt_set_passes(passes, info)

    def opt_set_passes(self, passes, info):
        self.opt_passes = passes
        self.opt_col_info = info
        self.opt_rerank()

    def opt_rerank(self):
        if not self.opt_passes:
            return
        try:
            a, _b = self.opt_periods_value()
        except ValueError:
            return
        d0 = self.date_from.date().toPython()
        d1 = self.date_to.date().toPython()
        mode = self.opt_rank.currentData()
        ranked, info = opt.rank_passes(self.opt_passes, self.cfg["rules"], mode, self._opt_min_trades(a, d0, d1), self.opt_top.value())
        self.opt_ranked = ranked[: self.opt_top.value()]
        self.opt_table.setRowCount(0)
        for k, p in enumerate(self.opt_ranked):
            i = self.opt_table.rowCount()
            self.opt_table.insertRow(i)
            params = ", ".join(f"{n}={v}" for n, v in p["params"].items())
            vals = [str(k + 1), f"{p['profit']:.2f}", "" if p["pf"] is None else f"{p['pf']:.2f}",
                    "" if p["dd_pct"] is None else f"{p['dd_pct']:.2f}", str(p["trades"]), params,
                    f"{p['score']:.1f}" if "score" in p else "", ""]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c in (0, 1, 2, 3, 4, 6):
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.opt_table.setItem(i, c, it)
        fit_columns(self.opt_table, stretch_col=5)
        if mode == "nlf":
            self.opt_status.setText(f"{info['total']} περάσματα συνολικά. {info['kept']} περνούν τα φίλτρα: κέρδος πάνω από 0, "
                                    f"profit factor τουλάχιστον {info['min_pf']}, τουλάχιστον {info['min_trades']} συναλλαγές στην περίοδο Α, "
                                    f"drawdown έως {info['max_dd']:.0f}%. Δείχνω τους {len(self.opt_ranked)} καλύτερους.")
        else:
            self.opt_status.setText(f"{info['total']} περάσματα συνολικά. Κατάταξη μόνο με κέρδος, χωρίς φίλτρα. "
                                    "Αυτά τα αποτελέσματα συχνά κάνουν overfitting, δηλαδή ταιριάζουν στο παρελθόν και όχι στο μέλλον.")
        self.opt_oos_btn.setEnabled(bool(self.opt_ranked))
        if not self.opt_ranked:
            self.opt_status.setText(self.opt_status.text() + " Κανένα πέρασμα δεν περνά τα φίλτρα. Δοκίμασε κατάταξη «Μόνο κέρδος» ή άλλα εύρη.")

    def opt_run_oos(self):
        if self._busy() or not self.opt_ranked:
            return
        terminal = self.terminal_combo.currentData()
        ea = self.opt_ea.text().strip()
        setf = self.opt_set.text().strip()
        if not terminal or not ea or not Path(ea).is_file() or not Path(setf).is_file():
            QMessageBox.warning(self, "Λείπουν στοιχεία", "Χρειάζονται MT5, EA και το αρχικό .set.")
            return
        try:
            a, b = self.opt_periods_value()
        except ValueError as e:
            QMessageBox.warning(self, "Ημερομηνίες", str(e))
            return
        s = self._settings()
        s["keep_open"] = False
        tinfo = next((t for t in self.cfg["terminals"] if t["path"] == terminal), {"name": ""})
        out_dir = JOBS_DIR / f"OOS_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        out_dir.mkdir(parents=True, exist_ok=True)
        self.oos_dir = out_dir
        items = []
        for k, p in enumerate(self.opt_ranked):
            cand = out_dir / f"candidate_{k + 1}.set"
            opt.build_candidate_set(setf, p["params"], cand, note=f"pass {p.get('pass')} από optimization")
            run_id = add_run({
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "terminal_name": tinfo["name"], "terminal_path": terminal,
                "ea_name": f"{Path(ea).name} [OOS #{k + 1}]",
                "symbol": s["symbol"], "timeframe": s["timeframe"], "date_from": b[0].isoformat(),
                "date_to": b[1].isoformat(), "status": "Στην ουρά"})
            items.append((k, run_id, ea, str(cand), dict(s, date_from=b[0].isoformat(), date_to=b[1].isoformat()), f"OOS #{k + 1}"))
        base = {"terminal": terminal, "settings": s, "rules": self.cfg["rules"], "ea_style": self.cfg.get("ea_style", 0)}
        self.worker = QueueWorker(items, base)
        self.worker.status.connect(lambda r, t: self.opt_table.item(r, 7).setText(t) if self.opt_table.item(r, 7) else None)
        self.worker.message.connect(lambda m: self.log.appendPlainText(m))
        self.worker.job_finished.connect(self.on_oos_finished)
        self.worker.all_done.connect(self.on_oos_done)
        self.worker.finished.connect(self._worker_cleanup)
        self.opt_oos_btn.setEnabled(False)
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.opt_status.setText(f"Τρέχει ο έλεγχος στην περίοδο Β ({b[0]} έως {b[1]}) για {len(items)} συνδυασμούς.")
        self.log.appendPlainText(f"Ξεκίνησε ο έλεγχος out of sample με {len(items)} τεστ.")
        self.worker.start()

    def on_oos_finished(self, row, run_id, result):
        update_run(run_id, status=result["status"], report_path=result.get("report_path", ""),
                   ini_path=result.get("ini_path", ""), log=result.get("log", ""),
                   verdict=result.get("verdict", ""),
                   metrics_json=json.dumps(result["metrics"], ensure_ascii=False) if result.get("metrics") else "")
        it = self.opt_table.item(row, 7)
        if it:
            it.setText(result["status"] + (f" · {result['verdict']}" if result.get("verdict") else ""))
            col = VERDICT_COLORS.get(result.get("verdict", ""))
            if col:
                it.setForeground(QColor(col))
        if result["status"] != "Ολοκληρώθηκε" and result.get("log"):
            self.log.appendPlainText(f"OOS #{row + 1}: {result['status']}\n{result['log']}")
        self.refresh_results()

    def on_oos_done(self):
        self.stop_btn.setEnabled(False)
        self.opt_oos_btn.setEnabled(bool(self.opt_ranked))
        self.opt_status.setText("Ο έλεγχος τελείωσε. Ένας συνδυασμός αξίζει μόνο αν περνά και στην περίοδο Β. "
                                "Δες όλες τις λεπτομέρειες στην καρτέλα Αποτελέσματα.")
        self.log.appendPlainText("Ο έλεγχος out of sample τελείωσε. Δες την καρτέλα Αποτελέσματα.")

    def _build_terminals_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        top = QHBoxLayout()
        add = QPushButton("＋ Προσθήκη MT5")
        add.clicked.connect(self.add_terminal)
        rem = QPushButton("Αφαίρεση επιλεγμένου")
        rem.setObjectName("secondary")
        rem.clicked.connect(self.remove_terminal)
        top.addWidget(add)
        top.addWidget(rem)
        self.copy_btn = QPushButton("Φτιάξε αντίγραφο για τεστ")
        self.copy_btn.setToolTip("Φτιάχνει ξεχωριστό αντίγραφο του επιλεγμένου MT5, μόνο για backtest. "
                                 "Έτσι το κανονικό σου MT5 μπορεί να μένει ανοιχτό και να τρέχει live.")
        self.copy_btn.clicked.connect(self.make_copy)
        self.open_copy_btn = QPushButton("Άνοιγμα αντιγράφου (σύνδεση)")
        self.open_copy_btn.setObjectName("secondary")
        self.open_copy_btn.setToolTip("Ανοίγει το αντίγραφο ώστε να συνδεθείς στον λογαριασμό σου μία φορά. Μετά κλείστο.")
        self.open_copy_btn.clicked.connect(self.open_copy)
        top.addWidget(self.copy_btn)
        top.addWidget(self.open_copy_btn)
        top.addStretch()
        layout.addLayout(top)
        self.terminal_table = QTableWidget(0, 4)
        self.terminal_table.setHorizontalHeaderLabels(["Όνομα", "terminal64.exe", "Φάκελος δεδομένων", "Κατάσταση"])
        style_table(self.terminal_table)
        self.terminal_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.terminal_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        layout.addWidget(self.terminal_table)
        hint = QLabel("Διάλεξε το terminal64.exe από τον φάκελο εγκατάστασης του MT5 (π.χ. C:\\Program Files\\...). "
                      "Μπορείς να προσθέσεις πολλά MT5 από διαφορετικούς brokers.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#9aabba;")
        layout.addWidget(hint)
        self.tabs.addTab(w, "MT5 Terminals")

    def add_terminal(self):
        path, _ = QFileDialog.getOpenFileName(self, "Διάλεξε terminal64.exe", "", "MetaTrader terminal (terminal64.exe terminal.exe)")
        if not path:
            return
        if not validate_terminal(path):
            QMessageBox.warning(self, "Μη έγκυρο", "Διάλεξε το αρχείο terminal64.exe.")
            return
        name, ok = QInputDialog.getText(self, "Όνομα", "Γράψε ένα όνομα για αυτό το MT5 (π.χ. NLF):")
        if not ok:
            return
        name = name.strip() or Path(path).parent.name
        if not any(t["path"].lower() == path.lower() for t in self.cfg["terminals"]):
            self.cfg["terminals"].append({"name": name, "path": path})
        self.cfg["selected_terminal"] = path
        save_config(self.cfg)
        self.refresh_terminals()
        if find_data_dir(path) is None:
            QMessageBox.warning(self, "Φάκελος δεδομένων",
                                "Δεν βρέθηκε ο φάκελος δεδομένων αυτού του MT5. Άνοιξε το MT5 μία φορά κανονικά και πρόσθεσέ το ξανά.")

    def _selected_terminal_row(self):
        r = self.terminal_table.currentRow()
        if r < 0 or self.terminal_table.item(r, 1) is None:
            return None
        return self.terminal_table.item(r, 0).text(), self.terminal_table.item(r, 1).text()

    def make_copy(self):
        sel = self._selected_terminal_row()
        if not sel:
            QMessageBox.information(self, "Επιλογή", "Διάλεξε πρώτα από τη λίστα το MT5 που θες να αντιγράψεις.")
            return
        name, path = sel
        if getattr(self, "copy_worker", None):
            QMessageBox.information(self, "Αντιγραφή", "Μια αντιγραφή τρέχει ήδη.")
            return
        if mt5.is_portable_copy(path):
            QMessageBox.information(self, "Αντίγραφο", "Αυτό είναι ήδη αντίγραφο για τεστ. Διάλεξε το κανονικό MT5.")
            return
        if not validate_terminal(path) or find_data_dir(path) is None:
            QMessageBox.warning(self, "MT5", "Δεν βρέθηκε το MT5 ή ο φάκελος δεδομένων του.")
            return
        base, hist = mt5.estimate_copy_size(path)
        gb = lambda b: f"{b / 1024 ** 3:.1f} GB" if b >= 1024 ** 3 else f"{b / 1024 ** 2:.0f} MB"
        box = QMessageBox(self)
        box.setWindowTitle("Αντίγραφο MT5 για τεστ")
        box.setText(f"Θα φτιαχτεί ξεχωριστό αντίγραφο του «{name}» (περίπου {gb(base)}), μόνο για backtest.\n\n"
                    f"Να αντιγραφεί και το ιστορικό τιμών (περίπου {gb(hist)});\n"
                    "Ναι: το πρώτο τεστ ξεκινά πιο γρήγορα, αλλά η αντιγραφή παίρνει περισσότερο χρόνο και χώρο.\n"
                    "Όχι: το αντίγραφο θα κατεβάσει μόνο του το ιστορικό στο πρώτο τεστ.")
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel)
        ans = box.exec()
        if ans == QMessageBox.StandardButton.Cancel:
            return
        self.copy_name = name
        self.copy_btn.setEnabled(False)
        self.copy_worker = CopyWorker(path, ans == QMessageBox.StandardButton.Yes)
        self.copy_worker.message.connect(lambda m: self.log.appendPlainText(m))
        self.copy_worker.done.connect(self._copy_done)
        self.copy_worker.finished.connect(lambda: setattr(self, "copy_worker", None))
        self.copy_worker.start()

    def _copy_done(self, exe, err):
        self.copy_btn.setEnabled(True)
        if err:
            self.log.appendPlainText("Η αντιγραφή απέτυχε: " + err)
            QMessageBox.warning(self, "Αντιγραφή", "Η αντιγραφή απέτυχε:\n" + err)
            return
        self.cfg["terminals"].append({"name": f"{self.copy_name} (αντίγραφο τεστ)", "path": exe})
        save_config(self.cfg)
        self.refresh_terminals()
        QMessageBox.information(
            self, "Το αντίγραφο είναι έτοιμο",
            "Το αντίγραφο προστέθηκε στη λίστα.\n\n"
            "Επόμενο βήμα: διάλεξέ το στη λίστα και πάτα «Άνοιγμα αντιγράφου (σύνδεση)». "
            "Αν δεν είσαι ήδη συνδεδεμένος, συνδέσου στον λογαριασμό σου. Μετά κλείσε το αντίγραφο.\n"
            "Από εκεί και πέρα διάλεξε το αντίγραφο στη «Νέα δοκιμή». Το κανονικό MT5 μπορεί να μένει ανοιχτό.")

    def open_copy(self):
        sel = self._selected_terminal_row()
        if not sel or not mt5.is_portable_copy(sel[1]):
            QMessageBox.information(self, "Επιλογή", "Διάλεξε πρώτα από τη λίστα ένα αντίγραφο για τεστ.")
            return
        if mt5.terminal_running(sel[1]):
            QMessageBox.information(self, "Ανοιχτό", "Το αντίγραφο είναι ήδη ανοιχτό.")
            return
        mt5.open_portable_copy(sel[1])
        self.log.appendPlainText("Άνοιξε το αντίγραφο MT5. Συνδέσου στον λογαριασμό σου και μετά κλείστο.")

    def remove_terminal(self):
        r = self.terminal_table.currentRow()
        if r < 0:
            return
        path = self.terminal_table.item(r, 1).text()
        self.cfg["terminals"] = [t for t in self.cfg["terminals"] if t["path"] != path]
        save_config(self.cfg)
        self.refresh_terminals()

    def refresh_terminals(self):
        self.terminal_combo.clear()
        self.terminal_table.setRowCount(0)
        for t in self.cfg["terminals"]:
            ok = validate_terminal(t["path"])
            data = find_data_dir(t["path"]) if ok else None
            self.terminal_combo.addItem(t["name"], t["path"])
            r = self.terminal_table.rowCount()
            self.terminal_table.insertRow(r)
            status = "Έτοιμο" if ok and data else ("Δεν βρέθηκε φάκελος δεδομένων" if ok else "Λείπει το αρχείο")
            if ok and data and mt5.is_portable_copy(t["path"]):
                status = "Έτοιμο · αντίγραφο μόνο για τεστ"
            for c, v in enumerate([t["name"], t["path"], str(data or ""), status]):
                self.terminal_table.setItem(r, c, QTableWidgetItem(v))
        fit_columns(self.terminal_table, stretch_col=3, max_width=480)
        i = self.terminal_combo.findData(self.cfg.get("selected_terminal", ""))
        if i >= 0:
            self.terminal_combo.setCurrentIndex(i)
        self.refresh_symbols()

    def refresh_symbols(self):
        if not hasattr(self, "symbol"):
            return
        current = self.symbol.currentText()
        path = self.terminal_combo.currentData()
        names = list_symbols(path) if path and validate_terminal(path) else []
        self.symbol.clear()
        self.symbol.addItems(names)
        self.symbol.setEditText(current)

    # ---------- Καρτέλα: Κανόνες ----------
    def _build_rules_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        r = self.cfg["rules"]
        group = QGroupBox("Κανόνες Prop Firm για τον έλεγχο")
        form = QFormLayout(group)
        self.rule_widgets = {}

        def dspin(key, lo, hi, step=0.1, dec=2):
            sp = QDoubleSpinBox()
            sp.setRange(lo, hi)
            sp.setDecimals(dec)
            sp.setSingleStep(step)
            sp.setValue(float(r[key]))
            self.rule_widgets[key] = sp
            return sp

        def ispin(key, lo, hi):
            sp = QSpinBox()
            sp.setRange(lo, hi)
            sp.setValue(int(r[key]))
            self.rule_widgets[key] = sp
            return sp

        self.rule_name = QLineEdit(r["name"])
        form.addRow("Όνομα προφίλ", self.rule_name)
        form.addRow("Αρχικό κεφάλαιο", dspin("start_balance", 100, 100000000, 1000, 2))
        form.addRow("Ημερήσιο drawdown %", dspin("daily_dd_pct", 0.1, 50))
        form.addRow("Συνολικό drawdown %", dspin("max_dd_pct", 0.1, 50))
        self.mode_combo = QComboBox()
        for label, code in (("Άγνωστο (έλεγξε και τα δύο)", "unknown"), ("Static (σταθερό)", "static"),
                            ("Trailing (ακολουθεί την κορυφή)", "trailing")):
            self.mode_combo.addItem(label, code)
        self.mode_combo.setCurrentIndex(max(self.mode_combo.findData(r["max_dd_mode"]), 0))
        form.addRow("Τύπος συνολικού drawdown", self.mode_combo)
        form.addRow("Μέγιστο ρίσκο ανά trade %", dspin("risk_per_trade_pct", 0.1, 20))
        form.addRow("Ελάχιστη διάρκεια trade (δευτερόλεπτα)", ispin("min_hold_sec", 0, 3600))
        form.addRow("Καλύτερη μέρα, μέγιστο % του κέρδους", dspin("best_day_max_pct", 1, 100, 1, 1))
        form.addRow("Κερδισμένο trade για πληρωμή, ελάχιστο % κεφαλαίου", dspin("qualifying_win_pct", 0.01, 10))
        form.addRow("Αριθμός τέτοιων trades", ispin("qualifying_wins_needed", 0, 1000))
        form.addRow("Ελάχιστο profit factor", dspin("min_profit_factor", 0.5, 10))
        form.addRow("Ελάχιστος αριθμός συναλλαγών", ispin("min_trades", 0, 100000))
        form.addRow("Ελάχιστο % πραγματικών ticks στο ιστορικό", ispin("min_history_quality", 0, 100))
        layout.addWidget(group)
        btns = QHBoxLayout()
        save = QPushButton("Αποθήκευση κανόνων")
        save.clicked.connect(self.save_rules)
        reset = QPushButton("Επαναφορά προεπιλογών NLF")
        reset.setObjectName("secondary")
        reset.clicked.connect(self.reset_rules)
        btns.addWidget(save)
        btns.addWidget(reset)
        btns.addStretch()
        layout.addLayout(btns)
        note = QLabel("Οι προεπιλογές είναι οι κανόνες NLF Instant Flex όπως γράφει το FAQ της NLF στις 2026-12-15:\n"
                      "• Ημερήσιο drawdown 3%: ακολουθεί το υψηλότερο equity της ημέρας και μηδενίζεται στο κλείσιμο της αγοράς.\n"
                      "• Συνολικό drawdown 4%: static, σταθερό από το αρχικό κεφάλαιο.\n"
                      "• Ρίσκο ανά trade 1% του αρχικού κεφαλαίου. Παράβαση: έκπτωση 15%, μετά 20%, και την τρίτη φορά κλείνει ο λογαριασμός.\n"
                      "• Ελάχιστος χρόνος θέσης 2 λεπτά. Πρώτη παράβαση: έκπτωση 50% στο μοίρασμα κερδών, δεύτερη: κλείνει ο λογαριασμός.\n"
                      "• Πληρωμή: 10 trades με κέρδος τουλάχιστον 0,5% το καθένα, consistency 15%. Όριο 500$ ανά κύκλο στα 50K.\n"
                      "• Stop loss δεν είναι υποχρεωτικό. Σαββατοκύριακο και ειδήσεις επιτρέπονται (κέρδη πάνω από 0,5% από red-folder ειδήσεις μπορούν να αφαιρεθούν).\n"
                      "Τα blog της NLF διαφωνούν σε κάποια σημεία με το FAQ. Οι κανόνες αλλάζουν, γι' αυτό έλεγξε το FAQ πριν βασιστείς σε αυτούς.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#9aabba;")
        layout.addWidget(note)
        layout.addStretch()
        self.tabs.addTab(w, "Κανόνες")

    def save_rules(self):
        rules = dict(self.cfg["rules"])
        for k, sp in self.rule_widgets.items():
            rules[k] = sp.value()
        rules["name"] = self.rule_name.text().strip() or "Προφίλ"
        rules["max_dd_mode"] = self.mode_combo.currentData()
        self.cfg["rules"] = rules
        save_config(self.cfg)
        self.log.appendPlainText("Οι κανόνες αποθηκεύτηκαν. Ισχύουν για τα επόμενα τεστ και αναλύσεις.")

    def reset_rules(self):
        self.cfg["rules"] = dict(DEFAULT_RULES)
        save_config(self.cfg)
        for k, sp in self.rule_widgets.items():
            sp.setValue(float(DEFAULT_RULES[k]))
        self.rule_name.setText(DEFAULT_RULES["name"])
        self.mode_combo.setCurrentIndex(self.mode_combo.findData(DEFAULT_RULES["max_dd_mode"]))

    # ---------- Καρτέλα: Τι άλλαξε ----------
    def _build_changelog_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        box = QPlainTextEdit()
        box.setReadOnly(True)
        parts = []
        for ver, date, items in CHANGES:
            parts.append(f"Έκδοση {ver} ({date})")
            parts += [f"  • {i}" for i in items]
            parts.append("")
        box.setPlainText("\n".join(parts))
        layout.addWidget(box)
        self.tabs.addTab(w, "Τι άλλαξε")


def main():
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())
