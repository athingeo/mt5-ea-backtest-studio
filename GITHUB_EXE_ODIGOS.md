# Πώς φτιάχνεις το .exe με GitHub (μία φορά, περίπου 10 λεπτά)

1. Μπες στο github.com με τον λογαριασμό σου.
2. Πάνω δεξιά πάτα το + και μετά New repository.
3. Όνομα: `mt5-ea-backtest-studio`. Διάλεξε Private. Πάτα Create repository.
4. Στη νέα σελίδα πάτα το link "uploading an existing file".
5. Άνοιξε τον φάκελο `MT5_EA_Backtest_Studio` (βγαλμένο από το ZIP) και σύρε μέσα στη σελίδα ΟΛΑ τα αρχεία και τους φακέλους.
   Πρέπει να περιλαμβάνεται ο φάκελος `.github`. Στα Windows ο Explorer τον δείχνει κανονικά.
6. Κάτω πάτα Commit changes.
7. Πάνω πάτα την καρτέλα Actions. Αν ρωτήσει, πάτα "I understand my workflows, go ahead and enable them".
8. Αριστερά διάλεξε "Build Windows program" και δεξιά πάτα Run workflow, μετά πάλι Run workflow.
9. Περίμενε 5 με 10 λεπτά μέχρι να γίνει πράσινο το ✓.
10. Πήγαινε στην κεντρική σελίδα του repository και δεξιά πάτα Releases. Κατέβασε το `MT5_EA_Backtest_Studio_Windows.zip`.
11. Κάνε Extract all και άνοιξε το `MT5 EA Backtest Studio.exe`.

Αν γίνει κόκκινο ✗ στο βήμα 9, πάτα πάνω του, άνοιξε το κόκκινο βήμα και στείλε μου φωτογραφία της οθόνης.
Για νέα έκδοση ανεβάζεις τα νέα αρχεία πάνω από τα παλιά και ξανατρέχεις το βήμα 8.
