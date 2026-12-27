"""Fictional loans and bank exports. No access to any GnuCash book."""

import csv
import io
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

from src import configuration, mortgage as loan
from src import extract_rbc_activity as app


ACCOUNTS = {"clearing": "Expenses:Loan payments", "interest": "Expenses:Interest",
            "liability": "Liabilities:Home"}
FIRST = loan.Statement("demo", date(2025, 1, 2), D("100000.00"), D("5"), D("500.00"),
                       date(2027, 1, 1), due=date(2025, 1, 16))
SECOND = replace(FIRST, day=date(2025, 1, 17), due=date(2025, 1, 30), balance=D("99639.60"))
CSV = "Date,Payment\n2025-01-16,500\n2025-01-16,50.00\n"
ANNUAL = """Royal Bank of Canada Annual Mortgage Statement
Mortgage Number: 000000-000 Statement Date: December 31, 2024
Prior (last year) $107,000.00 Current (this year) $100,000.00
Principal paid: Interest paid: $7,000.00 $6,000.00
Principal Payments -$7,000.00 Double-up® Payments $0.00
Prepayments $0.00 Skip-a-Payment® $0.00 Renewal Date is January 1, 2027"""
DETAILS = """Mortgage Type Fixed Rate Payment Frequency Bi-weekly Accelerated
December 31, 2024 Interest Paid this $6,000.00 Rate1 as of 5.000%
Rate as of 5.000% Principal and $500.00"""
DISCLOSURE = """Royal Bank of Canada Changes to Your Mortgage Terms Disclosure Statement
Mortgage Number: 000000-000 Statement Date: January 2, 2025
Mortgage Type Fixed Payment Accelerated Bi-Weekly Principal Balance $100,000.00
Payment Details Rate 5.000% Principal and $500.00 Total Instalment $500.00
Maturity Date January 1, 2027 Your mortgage payment is due: January 16, 2025"""


class MortgageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.pdf = self.root / "opening.pdf"
        self.end = self.root / "end.pdf"
        self.csv = self.root / "payments.csv"
        self.csv.write_text(CSV)
        self.out = self.root / "import.csv"
        self.report = self.root / "report.csv"
        self.docs = {self.pdf: FIRST, self.end: SECOND}
        self.enterContext(patch.object(loan, "read_pdf", side_effect=self.docs.__getitem__))
        self.enterContext(patch.object(app, "MORTGAGE_SETTINGS", ACCOUNTS))

    def batch(self, *paths, start="2025-01-03", **kwargs):
        return app.process_files(paths or [self.pdf, self.csv, self.end], mortgage=True,
                                 from_date=start, **kwargs)

    def test_read_and_validate_statement_amounts_and_terms(self):
        annual = loan.parse_statement(ANNUAL, DETAILS)
        self.assertTrue(annual.annual)
        self.assertEqual(annual.principal, D(7000))
        self.assertEqual(loan.parse_statement(DISCLOSURE), replace(FIRST, loan="000000-000"))
        for text, detail in [(ANNUAL.replace("107,000", "108,000"), DETAILS),
                             (ANNUAL, DETAILS.replace("6,000", "7,000")),
                             (ANNUAL, DETAILS.replace("Fixed", "Variable")),
                             (DISCLOSURE.replace("Total Instalment $500", "Total Instalment $550"), ""),
                             (DISCLOSURE.replace("January 16", "February 16"), ""),
                             ("unrelated", "")]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                loan.parse_statement(text, detail)

    def test_reconstruct_partial_year_and_reject_unverified_extras(self):
        end = loan.parse_statement(ANNUAL, DETAILS)
        day = date(2024, 12, 23)
        rows = loan.allocate([end], {day: [D(500)]}, date(2024, 12, 20))
        self.assertEqual(rows[0]["Balance"], D(100000))
        self.assertEqual(rows[0]["Opening"], D("100309.81"))
        self.assertIn("backwards", rows[0]["Details"])
        for doc in (replace(end, prior_rate=D(4)), replace(end, adjustment=D(1)),
                    replace(end, extra=D(10))):
            with self.assertRaises(ValueError):
                loan.allocate([doc], {day: [D(500)]}, day)
        with self.assertRaises(ValueError):
            loan.allocate([end], {day: [D(500), D(10)]}, day)

    def test_pdf_only_is_review_and_forecast_only(self):
        b = self.batch(self.pdf, start=None)
        self.assertFalse(b.errors or b.rows)
        forecast = [r for r in b.checks if r["Status"] == "Forecast"]
        self.assertEqual(forecast[0]["Date"], "2025-01-16")
        self.assertLess(forecast[-1]["Date"], str(FIRST.maturity))
        b.save(self.report, report=True)
        with self.assertRaises(ValueError):
            b.save(self.out)
        self.assertFalse(self.out.exists())

    def test_each_withdrawal_balances_without_creating_bank_movement(self):
        b = self.batch()
        self.assertFalse(b.errors)
        self.assertEqual(len(b.rows), 2)
        self.assertEqual([r["Value"] for r in b.splits()],
                         list(map(D, ["310.40", "189.60", "-500", "50", "-50"])))
        self.assertEqual({r["Account"] for r in b.splits()}, set(ACCOUNTS.values()))
        self.assertEqual([r["Transaction ID"] for r in b.splits()], ["T000001"] * 3 + ["T000002"] * 2)
        self.assertIn("99,639.60", b.mortgage_summary)
        with self.assertRaises(ValueError):
            app.import_row(b.rows[0])
        b.save(self.out)
        with self.out.open() as f:
            self.assertEqual(next(csv.reader(f)), app.SPLIT_COLUMNS)
        with self.assertRaises(ValueError):
            b.save(self.csv)
        with self.assertRaises(ValueError):
            b.save(self.out, prices=True)

    def test_cent_rounding_is_disclosed_and_material_mismatch_blocks_everything(self):
        self.docs[self.end] = replace(SECOND, balance=D("99639.61"))
        b = self.batch()
        self.assertEqual(b.rows[0]["Interest"], D("189.61"))
        self.assertEqual(next(r for r in b.checks if r["Status"] == "Matched")["Difference"], D(".01"))
        self.docs[self.end] = replace(SECOND, balance=D("99640.60"))
        b = self.batch()
        self.assertTrue(b.errors)
        self.assertFalse(b.rows)
        with self.assertRaises(ValueError):
            b.save(self.out, allow_partial=True)
        b.save(self.report, report=True)

    def test_date_filter_uses_prior_payments_only_for_calculation(self):
        self.csv.write_text(CSV + "2025-01-30,500\n")
        b = self.batch(self.pdf, self.csv, start="2025-01-20", provisional=True)
        self.assertFalse(b.errors)
        self.assertEqual([r["Date"] for r in b.rows], ["2025-01-30"])
        prior = next(r for r in b.checks if r["Status"] == "Provisional")
        self.assertEqual(prior["Opening"], SECOND.balance)
        self.assertFalse(any(r["Status"] == "Forecast" for r in b.checks))

    def test_unconfirmed_payments_are_held_by_default(self):
        self.csv.write_text(CSV + "2025-01-30,500\n")
        held = self.batch()
        self.assertEqual(len(held.rows), 2)
        self.assertIn("held", held.mortgage_summary)
        self.assertEqual(len(self.batch(provisional=True).rows), 3)
        self.assertFalse(self.batch(self.pdf, self.csv).rows)
        self.assertTrue(self.batch(self.csv).errors)
        for start in (None, "2025-02-30", "2025-02-01", "nonsense"):
            self.assertTrue(self.batch(start=start).errors)

    def test_rbc_export_overlap_and_disagreement(self):
        other = self.root / "other.csv"
        header = ",".join(loan.RBC_HEADER) + "\n"
        regular = "Chequing,0000,1/16/2025,,MORTGAGE PAYMENT,,-500.00,\n"
        extra = regular.replace("-500", "-50")
        other.write_text(header + regular + extra + regular.replace("MORTGAGE PAYMENT", "GROCERIES"))
        b = self.batch(self.pdf, self.end, self.csv, other)
        self.assertEqual((len(b.rows), b.duplicates), (2, 2))
        for bad in (regular, regular + regular, extra + regular.replace("0000", "0001"),
                    regular.replace("-500", "500"), regular.replace("PAYMENT", "REVERSAL")):
            other.write_text(header + bad)
            b = self.batch(self.pdf, self.end, self.csv, other)
            self.assertTrue(b.errors)
            self.assertFalse(b.rows)

    def test_intervening_disclosure_cannot_hide_a_missing_first_debit(self):
        self.csv.write_text("Date,Payment\n2025-01-30,500\n")
        b = self.batch(start="2025-01-14", provisional=True)
        self.assertTrue(b.errors)
        self.assertFalse(b.rows)
        self.assertIn("2025-01-16", next(iter(b.errors.values())))

    def test_missing_payments_renewal_and_conflicting_documents_block_export(self):
        for payments in (CSV.replace("01-16", "01-24"), CSV + "2025-02-13,500\n",
                         CSV + "2025-01-16,50\n", CSV.replace(",500", ",499"),
                         CSV.replace("50.00", "-50.00")):
            self.csv.write_text(payments)
            self.assertTrue(self.batch().errors)
        self.csv.write_text(CSV)
        for doc in (replace(SECOND, rate=D(4)), replace(SECOND, loan="unrelated"),
                    replace(SECOND, maturity=date(2028, 1, 1)), replace(SECOND, day=FIRST.day)):
            self.docs[self.end] = doc
            self.assertTrue(self.batch().errors)

    def test_cli_uses_multi_split_and_requires_date_for_withdrawals(self):
        args = ["--mortgage", "-o", str(self.out), "--report", str(self.report),
                str(self.pdf), str(self.csv), str(self.end)]
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(app.main(args), 1)
            self.assertFalse(self.out.exists())
            self.assertEqual(app.main(args + ["--from-date", "2025-01-03"]), 0)
        with self.out.open() as f:
            reader = csv.DictReader(f)
            self.assertEqual(reader.fieldnames, app.SPLIT_COLUMNS)
            self.assertEqual(len(list(reader)), 5)

    def test_settings_round_trip_and_unsafe_account_paths(self):
        path = self.root / "config.ini"
        settings = configuration.Settings(path, lambda _: None)
        settings.accounts = [("000000", "Assets:Portfolio")]
        settings.mortgage = dict(ACCOUNTS)
        settings.save()
        self.assertEqual(configuration.Settings(path, lambda _: None).mortgage, ACCOUNTS)
        original = path.read_bytes()
        for key, value in [("interest", ACCOUNTS["clearing"]), ("clearing", "Assets:Bank"),
                           ("liability", "Expenses:Debt"), ("interest", "")]:
            settings.mortgage = dict(ACCOUNTS, **{key: value})
            with self.assertRaises(configuration.InvalidSetting):
                settings.save()
        self.assertEqual(path.read_bytes(), original)
