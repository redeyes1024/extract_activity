"""Fictional, single-fund Sun Life plan statements and comparison records."""

import csv
import io
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import Mock, patch

from src import extract_rbc_activity as app, sun_statements as st
from tests.test_sun_life import CLEAN, SETTINGS


SUMMARY = """How my Registered Retirement Savings Plan's value changed
Value of my plan on January 1, 2026 . . . $0.00
My contributions . . . $100.00
Voluntary Matched: $100.00
My employer's contributions . . . $50.00
Contributed: $50.00
My investment gains and losses . . . -$6.00
Value of my plan on March 31, 2026 . . . $144.00"""
HOLDINGS = """Account number: 1 234567890 Page 2 of 3
My investments
INVESTMENT NAME NUMBER OF UNITS MAR 31, 2026 MAR 31, 2026
Balanced
Example Fund 6.00001 $24.0000 $144.00
Total investments $144.00"""


def statement():
    return st.parse_statement(SUMMARY, HOLDINGS, SETTINGS["fund_name"])


class PlanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = self.root / "plan.pdf"
        self.other = self.root / "previous.PDF"
        self.later = self.root / "check.pdf"
        self.source = self.root / "activity.csv"
        self.source.write_text(CLEAN)
        self.output = self.root / "prices.csv"
        self.enterContext(patch.multiple(app, CONFIG_ERROR="", SUN_SETTINGS=SETTINGS.copy()))

    def process(self, mapping, *extra):
        with patch.object(st, "read_pdf", side_effect=lambda path, fund: mapping[path]):
            return app.process_files([*mapping, *extra], statements=True)

    def test_only_validated_closing_prices_can_be_exported(self):
        with patch.object(st.pdfplumber, "open") as opened:
            pages = [Mock(), Mock()]
            pages[0].extract_text.return_value = SUMMARY
            pages[1].extract_text.return_value = HOLDINGS
            opened.return_value.__enter__.return_value.pages = pages
            batch = app.process_files([self.plan], statements=True)
        self.assertFalse(batch.errors)
        self.assertFalse(batch.rows)
        self.assertEqual(batch.checks[0]["Gain YTD"], D("-6.00"))
        self.assertNotIn("Payroll", batch.checks[0])
        self.assertEqual(batch.checks[0]["Activity"], "No activity CSV")
        self.assertNotIn("234567890", str(batch.checks))
        with self.assertRaises(ValueError):
            batch.save(self.output)
        with self.assertRaises(ValueError):
            batch.save(self.plan, prices=True)
        batch.save(self.output, prices=True)
        self.assertEqual(self.output.read_text(), "Date,Amount\n2026-03-31,24.0000\n")
        batch.save(self.output, report=True)
        with self.output.open() as f:
            self.assertEqual(csv.DictReader(f).fieldnames, st.REPORT_COLUMNS)

    def test_invalid_summary_and_holdings(self):
        cases = [
            (SUMMARY.replace("January 1", "January 2"), HOLDINGS),
            (SUMMARY.replace("-$6", "-$7"), HOLDINGS),
            (SUMMARY.replace("Matched: $100", "Matched: $99"), HOLDINGS),
            (SUMMARY.replace("Contributed: $50", "Contributed: $51"), HOLDINGS),
            (SUMMARY, HOLDINGS.replace("MAR 31", "MAR 30")),
            (SUMMARY, HOLDINGS.replace("6.00001", "6.10001")),
            (SUMMARY, HOLDINGS.replace("$24.0000", "$0.0000")),
            (SUMMARY, HOLDINGS.replace("Example", "Another")),
            (SUMMARY, HOLDINGS.replace("Total investments $144", "Total investments $145")),
            (SUMMARY, HOLDINGS + "\nSecond Fund 1.00000 $1.0000 $1.00"),
        ]
        for summary, holdings in cases:
            with self.subTest(summary=summary, holdings=holdings), self.assertRaises(ValueError):
                st.parse_statement(summary, holdings, SETTINGS["fund_name"])

    def test_dates_sorted_and_cumulative_totals_reset_each_year(self):
        march = statement()
        june = replace(march, day=date(2026, 6, 30), member=D("140"), employer=D("60"),
                       units=D("8.00001"), closing=D("192"), gain=D("-8"))
        new = replace(march, day=date(2027, 3, 31), opening=D("192"), closing=D("336"), units=D("14"))
        batch = self.process({self.plan: june, self.other: march, self.later: new})
        self.assertFalse(batch.errors)
        a,b,c = batch.checks
        self.assertEqual(b["Start"], "2026-04-01")
        self.assertEqual(b["Contributions"], D("50"))
        self.assertEqual(b["Units added"], D("2"))
        self.assertEqual(c["Start"], "2027-01-01")
        self.assertEqual(c["Contributions"], D("150"))
        self.assertNotIn("Units added", c)

    def test_prior_december_required_for_nonzero_opening_units(self):
        s = replace(statement(), opening=D("240"), closing=D("384"), units=D("16.00001"))
        alone = self.process({self.plan: s}, self.source)
        self.assertEqual(alone.checks[0]["Activity"], "Cash only")
        self.assertNotIn("Unit diff", alone.checks[0])
        previous = replace(statement(), day=date(2025, 12, 31), closing=D("240"), units=D("10"))
        together = self.process({self.plan: s, self.other: previous}, self.source)
        self.assertEqual(together.checks[-1]["Activity"], "Match")
        self.assertEqual(together.checks[-1]["Unit diff"], 0)
        wrong = self.process({self.plan: s, self.other: replace(previous, closing=D("241"))})
        self.assertIn(self.plan, wrong.errors)
        with self.assertRaises(ValueError):
            wrong.save(self.output, prices=True, allow_partial=True)

    def test_activity_compares_by_role_ignoring_copies(self):
        copy = self.root / "copy.csv"
        copy.write_text(CLEAN)
        batch = self.process({self.plan: statement()}, self.source, copy)
        row = next(r for r in batch.checks if "Price" in r)
        self.assertEqual(row["Activity"], "Match")
        self.assertEqual(batch.duplicates, 2)
        self.assertFalse(batch.rows)
        reversed_roles = CLEAN.replace("Member", "temp").replace("Employer", "Member").replace("temp", "Employer")
        self.source.write_text(reversed_roles)
        batch = self.process({self.plan: statement()}, self.source)
        self.assertEqual(batch.checks[0]["Activity"], "Check activity")
        self.assertEqual(batch.checks[0]["Employer buy diff"], D("50"))

    def test_only_plan_pdfs_are_accepted_and_errors_block_price_export(self):
        for count in (1, 2):
            with self.subTest(count=count), patch.object(st.pdfplumber, "open") as opened:
                pages = [Mock() for _ in range(count)]
                for page in pages:
                    page.extract_text.return_value = "Pay Date: 03/15/2026"
                opened.return_value.__enter__.return_value.pages = pages
                batch = app.process_files([self.other, self.source], statements=True)
                self.assertIn(self.other, batch.errors)
                self.assertFalse(batch.rows)
                self.assertFalse(batch.prices)
                with self.assertRaises(ValueError):
                    batch.save(self.output, prices=True)

    def test_statement_totals_keep_voluntary_breakdown_with_only_fund_configured(self):
        summary = SUMMARY.replace("Voluntary Matched: $100.00", "Voluntary Matched: $80.00\nVoluntary: $20.00")
        parsed = st.parse_statement(summary, HOLDINGS, SETTINGS["fund_name"])
        with patch.object(app, "SUN_SETTINGS", {"fund_name": SETTINGS["fund_name"]}):
            batch = self.process({self.plan: parsed}, self.source)
        self.assertFalse(batch.errors)
        self.assertEqual(batch.checks[0]["Voluntary YTD"], D("20.00"))
        self.assertEqual(batch.checks[0]["Member YTD"], D("100.00"))
        self.assertEqual(batch.checks[0]["Activity"], "Match")
        self.assertNotIn("Payroll", st.REPORT_COLUMNS)
        self.assertFalse(any("pay" in key.lower() for key in st.REPORT_COLUMNS))

    def test_duplicates_conflicts_different_plans_and_missing_plan(self):
        s = statement()
        one = self.process({self.plan: s, self.other: s})
        self.assertEqual((len(one.prices), one.duplicates), (1, 1))
        for changes in ({"account": "other"}, {"price": D("25.00")}):
            conflict = self.process({self.plan: s, self.other: replace(s, **changes)})
            self.assertEqual(len(conflict.errors), 2)
            self.assertFalse(conflict.prices)
        self.assertTrue(self.process({}, self.source).errors)

    def test_arithmetic_discrepancy_is_reported_without_creating_a_trade(self):
        self.source.write_text(CLEAN.replace("4.00001", "3.00001"))
        batch = self.process({self.plan: statement()}, self.source)
        row = batch.checks[0]
        self.assertEqual(row["Unit diff"], D("-1"))
        self.assertIn("differs from CAD", row["Details"])
        self.assertEqual(row["Status"], "Review")
        self.assertFalse(batch.rows)
        self.assertTrue(app.process_files([self.source], website=True).errors)

    def test_outside_coverage_and_bad_inputs_cannot_silently_pass(self):
        self.source.write_text(CLEAN.replace("2026", "2027"))
        batch = self.process({self.plan: statement()}, self.source)
        self.assertEqual(batch.checks[-1]["Status"], "Outside range")
        self.source.write_text("invalid\n")
        batch = self.process({self.plan: statement()}, self.source)
        self.assertIn(self.source, batch.errors)
        batch.save(self.output, report=True)
        self.assertIn("ERROR", self.output.read_text())
        with self.assertRaises(ValueError):
            batch.save(self.output, prices=True)

    def test_command_line_writes_prices_and_report_only(self):
        report = self.root / "review.csv"
        with patch.object(st, "read_pdf", return_value=statement()), patch("sys.stdout", new_callable=io.StringIO):
            args = ["--sun-statements", "--report", str(report), "--prices", str(self.output), str(self.plan)]
            self.assertEqual(app.main(args), 0)
            self.assertIn("24.0000", self.output.read_text())
            self.assertIn("Validated", report.read_text())
        with patch("sys.stderr", new_callable=io.StringIO), self.assertRaises(SystemExit):
            app.main(["--sun-statements", "-o", str(self.output), str(self.plan)])
