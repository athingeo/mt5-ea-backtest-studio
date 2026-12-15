import json
import os
import shutil
import sys
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QDate, Qt, QThread, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDateEdit, QDoubleSpinBox, QFileDialog,
    QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QTableWidget,
    QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from . import APP_TITLE, VERSION
from .analysis import render_extra, render_markdown
from .changelog import CHANGES
from .config import DEFAULT_RULES, JOBS_DIR, load_config, save_config
from .database import add_run, delete_run, get_run, init_db, list_runs, update_run
from . import mt5
from .mt5 import find_data_dir, list_symbols, validate_terminal
from .runner import analyze_existing, run_job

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
        rem = QPushButton("Αφαίρεση επιλεγμένου")
        rem.setObjectName("secondary")
        rem.clicked.connect(self.remove_ea)
        for b in (add, setb, rem):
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
        note = QLabel("Κλείσε το MT5 πριν την εκκίνηση. Η εφαρμογή το ανοίγει μόνη της για κάθε τεστ και το κλείνει στο τέλος. "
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

    def start_queue(self):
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
