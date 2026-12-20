"""Δοκιμή για το 0.4.6: άδεια αναφορά = το τεστ δεν ξεκίνησε. Τρέξε: python tests/test_not_started.py"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio.report import parse_report
from studio.runner import report_not_started, not_started_message, analyze_existing

FIX = ROOT / "tests" / "fixtures" / "empty_report.htm"


def test_empty_report_detected():
    parsed = parse_report(FIX)
    assert parsed["deals"] == []
    assert parsed["initial_deposit"] == 0.0
    assert report_not_started(parsed) is True


def test_message_has_causes_and_log_lines():
    log = ("2026.12.20 08:25:41.000\tCore 1\tXAUUSD: cloud servers switched off\n"
           "2026.12.20 08:25:42.000\tCore 1\tBB handle failed for EURUSD\n"
           "2026.12.20 08:25:42.100\tCore 1\tinitialization failed")
    msg = not_started_message(log)
    assert "δεν έτρεξε καθόλου" in msg
    assert "InpSymbols=EURUSD" in msg
    assert "BB handle failed for EURUSD" in msg
    assert "cloud servers" not in msg


def test_message_without_log():
    assert "Journal" in not_started_message("")


def test_manual_analysis_returns_clear_error():
    metrics, meta = analyze_existing(FIX, {"start_balance": 50000})
    assert "error" in metrics and "δεν έτρεξε καθόλου" in metrics["error"]


def test_normal_report_not_flagged(tmp_path=None):
    import tempfile
    text = FIX.read_text(encoding="utf-8", errors="ignore").replace("<b>0.00</b></td>\n   </tr>\n   <tr align=\"right\">\n      <td nowrap colspan=\"3\" >Μόχλευση:",
                                                                   "<b>50000.00</b></td>\n   </tr>\n   <tr align=\"right\">\n      <td nowrap colspan=\"3\" >Μόχλευση:")
    d = Path(tempfile.mkdtemp()) / "r.htm"
    d.write_text(text, encoding="utf-8")
    parsed = parse_report(d)
    assert parsed["initial_deposit"] == 50000.0, parsed["initial_deposit"]
    assert report_not_started(parsed) is False


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("OK", name)
