"""Fictional Sun Life website activity. No network, real accounts or prices."""

import csv
import io
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

from src import extract_rbc_activity as app, sun_life as sun
from src.configuration import InvalidSetting, Settings

SETTINGS = {
    "fund_name": "Example Fund",
    "cash_account": "Assets:Group:Cash",
    "member_income_account": "Income:Member",
    "employer_income_account": "Income:Employer",
    "investment_account": "Assets:Group:Fund",
}
WEB = """Date\tPlan\tActivity/Description\tAmount
12 Mar 2026\tRRSP\t
Contribution (Member)
Example Fund
4.00001 units at $25.0000
$100.00
Contribution (Employer)
Example Fund
2.00000 units at $25.0000
$50.00
30 Dec 2025\tRRSP\t
Contribution (Member)
Example Fund
1.00000 units at $24.0000
$24.00"""
CLEAN = """Date,Plan,Activity/Description,Units,desc,Price,Amount
12 Mar 2026,RRSP,Contribution (Member)Example Fund,4.00001, units at ,$25.0000,100.00
12 Mar 2026,RRSP,Contribution (Employer) Example Fund,2, units at ,$25.00,$50.00
"""


class SunLifeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pdf = self.root / "plan.PDF"
        self.web = self.root / "web.csv"
        self.clean = self.root / "clean.CSV"
        self.output = self.root / "out.csv"
        self.web.write_text(WEB, encoding="utf-8-sig")
        self.clean.write_text(CLEAN)
        self.enterContext(patch.multiple(app, CONFIG_ERROR="", SUN_SETTINGS=SETTINGS.copy()))

    def exported(self, batch):
        batch.save(self.output)
        with self.output.open() as file:
            reader = csv.DictReader(file)
            self.assertEqual(reader.fieldnames, app.COLUMNS)
            rows = list(reader)
        self.assertTrue(all(r["Transaction Commodity"] == "CAD" for r in rows))
        return rows

    def test_website_creates_both_legs_once_and_holds_incomplete_dates(self):
        batch = app.process_files([self.web, self.clean], website=True)
        self.assertEqual(batch.duplicates, 2)
        rows = self.exported(batch)
        self.assertEqual([r["Action"] for r in rows], ["Deposit", "Buy"] * 2)
        for deposit, buy, role in zip(rows[::2], rows[1::2], ("Member", "Employer"), strict=True):
            self.assertEqual(deposit["Transfer Account"], "Income:" + role)
            self.assertEqual(deposit["Account"], buy["Transfer Account"])
            self.assertEqual(buy["Account"], SETTINGS["investment_account"])
            self.assertEqual(deposit["Value"], buy["Value"])
            self.assertEqual(deposit["Amount"], buy["Value"])
            self.assertEqual(deposit["Price"], "")
            self.assertEqual(deposit["Date"], buy["Date"])
            self.assertEqual(buy["Date"], "2026-03-12")
            self.assertIn("posting date", deposit["Notes"])
            self.assertEqual(deposit["Description"], buy["Description"])
        self.assertEqual(rows[1]["Amount"], "4.00001")
        self.assertIn("6.00001 units", batch.sun_summary())
        self.assertIn("Member $100.00 · Employer $50.00 · Total $150.00", batch.sun_summary())
        self.assertIn("Held out of export: 2025-12-30", batch.sun_summary())
        self.assertEqual(batch.checks[-1]["Status"], "Held")
        self.assertEqual(batch.checks[-1]["Member"], Decimal(24))
        self.assertEqual(batch.prices, [{"Date": "2026-03-12", "Amount": Decimal(25)}])

    def test_website_preserves_repeated_purchases_and_verified_voluntary_dates(self):
        self.clean.write_text(CLEAN + CLEAN.splitlines(keepends=True)[1])
        batch = app.process_files([self.web, self.clean], website=True, include_unpaired=True)
        self.assertEqual(batch.duplicates, 2)
        self.assertEqual(len(batch.rows), 8)
        self.assertIn("Total $274.00", batch.sun_summary())
        self.assertIn("Only one contributor on 2025-12-30", batch.sun_summary())
        self.assertEqual(len(batch.prices), 2)
        filtered = app.process_files([self.web], website=True, from_date="2026-03-12")
        self.assertEqual(filtered.checks[-1]["Status"], "Before range")
        self.assertEqual(len(filtered.rows), 4)

    def test_website_combines_split_copies_before_checking_dates(self):
        header, member, employer = CLEAN.splitlines(keepends=True)
        self.clean.write_text(header + employer)
        self.web.write_text(header + member)
        batch = app.process_files([self.web, self.clean], website=True)
        self.assertEqual(len(batch.rows), 4)
        self.assertTrue(all(c["Status"] == "Deposit + Buy" for c in batch.checks))

    def test_website_never_adds_conflicting_copies_or_publishes_ambiguous_prices(self):
        for change in (CLEAN.replace("4.00001", "5").replace("100.00", "125.00"),
                       CLEAN.replace("$25.00,$50.00", "$26.00,$52.00")):
            with self.subTest(change=change):
                self.clean.write_text(change)
                batch = app.process_files([self.web, self.clean], website=True,
                                          from_date="2026-01-01", include_unpaired=True)
                self.assertFalse(batch.rows)
                self.assertFalse(batch.prices)
                self.assertIn("Held", {c["Status"] for c in batch.checks})
                with self.assertRaises(ValueError):
                    batch.save(self.output, prices=True)
        batch = app.process_files([self.clean], website=True)
        self.assertIn("Conflicting fund prices", batch.checks[0]["Details"])
        self.assertFalse(batch.rows)

    def test_website_requires_valid_csv_even_outside_range_and_separate_source(self):
        for files in ([self.pdf], [self.pdf, self.web]):
            batch = app.process_files(files, website=True)
            self.assertEqual(len(batch.errors), len(files))
            self.assertFalse(batch.rows)
        self.web.write_text(WEB.replace("\n$24.00", "\n$34.00"))
        batch = app.process_files([self.web], website=True, from_date="2026-01-01")
        self.assertIn(self.web, batch.errors)
        self.assertFalse(batch.rows)
        self.assertFalse(batch.prices)
        for opts in (dict(website=True, statements=True), dict(statements=True, include_unpaired=True),
                     dict(statements=True, from_date="2026-01-01"), dict(include_unpaired=True)):
            with self.assertRaises(ValueError):
                app.process_files([self.clean], **opts)

    def test_website_cli_preserves_displayed_price_and_excludes_held_dates(self):
        with patch("sys.stdout", new_callable=io.StringIO) as log:
            self.assertEqual(app.main(["--sun-website", "--prices", str(self.output), str(self.web)]), 0)
        self.assertIn("Held", log.getvalue())
        self.assertEqual(self.output.read_text(), "Date,Amount\n2026-03-12,25.0000\n")
        with patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(app.main(["--sun-website", "--include-unpaired", "-o",
                                       str(self.output), str(self.web)]), 0)
        with self.output.open() as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), 6)

    def test_failed_file_cannot_hide_good_rows_or_write_a_partial_csv(self):
        self.clean.write_text(CLEAN.replace("$50.00", "$55.00"))
        batch = app.process_files([self.clean, self.web], website=True)
        self.assertIn("Line 3", batch.errors[self.clean])
        self.assertEqual(batch.duplicates, 0)
        self.assertEqual(len(batch.rows), 4)
        with self.assertRaises(ValueError):
            batch.save(self.output)
        self.assertFalse(self.output.exists())

    def test_invalid_plan_fund_activity_price_and_truncated_web_file(self):
        for source in (WEB.replace("RRSP", "TFSA"), WEB.replace("Example", "Other"),
                       WEB.replace("(Member)", "(Transfer)"), WEB.replace("$25.0000", "NaN"),
                       WEB.replace("4.00001", "4.000012"), WEB.rsplit("\n", 1)[0], WEB + "\nextra"):
            with self.subTest(source=source):
                self.web.write_text(source)
                batch = app.process_files([self.web], website=True)
                self.assertIn(self.web, batch.errors)
                self.assertFalse(batch.rows)

    def test_sources_cannot_be_mixed_or_implicitly_treated_as_sun_life(self):
        for paths, options in (([self.pdf, self.web], {}), ([self.pdf], {"from_date": "2026-01-01"}),
                               ([self.web], {"from_date": "2026-02-30"})):
            batch = app.process_files(paths, website=True, **options)
            self.assertEqual(len(batch.errors), len(paths))
        self.assertTrue(app.process_files([self.web]).errors)

    def test_cli_date_filter_and_header(self):
        with patch("sys.stdout", new_callable=io.StringIO) as log:
            self.assertEqual(app.main(["--sun-website", "--from-date", "2026-01-01",
                                       "-o", str(self.output), str(self.web)]), 0)
        self.assertIn("Deposits and purchases", log.getvalue())
        with self.output.open() as stream:
            self.assertEqual([r["Action"] for r in csv.DictReader(stream)], ["Deposit", "Buy"] * 2)

    def test_retired_cli_option_cannot_silently_export_new_deposits(self):
        with patch("sys.stderr", new_callable=io.StringIO), self.assertRaises(SystemExit) as error:
            app.main(["--sun-life", "-o", str(self.output), str(self.web)])
        self.assertEqual(error.exception.code, 2)
        self.assertFalse(self.output.exists())

    def test_website_report_contains_only_activity_fields(self):
        batch = app.process_files([self.web], website=True)
        batch.save(self.output, report=True)
        with self.output.open() as stream:
            reader = csv.DictReader(stream)
            self.assertEqual(reader.fieldnames, sun.REPORT_COLUMNS)
            self.assertEqual([r["Status"] for r in reader], ["Deposit + Buy", "Deposit + Buy", "Held"])
            self.assertEqual(reader.fieldnames, ["Status", "Source", "Date", "Member", "Employer",
                                                 "Units", "Price", "Duplicates skipped", "Details"])

    def test_same_day_member_purchases_remain_separate(self):
        self.clean.write_text(CLEAN + "12 Mar 2026,RRSP,Contribution (Member)Example Fund,3,units at,25,75.00\n")
        batch = app.process_files([self.clean], website=True)
        self.assertEqual([r["Value"] for r in batch.rows[::2]], [Decimal(100), Decimal(50), Decimal(75)])
        self.assertEqual([r["Amount"] for r in batch.rows[1::2]], [Decimal("4.00001"), Decimal(2), Decimal(3)])
        self.assertEqual(len(batch.prices), 1)

    def test_settings_backup_and_validation_independent_of_rbc(self):
        path = self.root / "config.ini"
        draft = Settings(path, Mock())
        draft.sun_life = SETTINGS.copy()
        draft.save()
        backup = self.root / "backup.ini"
        draft.backup(backup)
        draft.sun_life["cash_account"] = SETTINGS["investment_account"]
        with self.assertRaises(InvalidSetting):
            draft.save()
        self.assertEqual(draft.restore(backup).sun_life, SETTINGS)
        draft.sun_life = dict(SETTINGS, investment_account="")
        draft.save()
        with patch.object(app, "SUN_SETTINGS", draft.sun_life):
            self.assertTrue(app.process_files([self.web], website=True).errors)
        draft.sun_life = {key: SETTINGS[key] if key == "fund_name" else "" for key in SETTINGS}
        draft.save()
        self.assertEqual(Settings(path, Mock()).sun_life, draft.sun_life)
