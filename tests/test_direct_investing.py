"""Synthetic activity exports. Never open a GnuCash book or real brokerage files."""

import csv
import io
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from src import direct_investing as di
from src import extract_rbc_activity as app
from src.configuration import InvalidSetting, Settings, direct_rows


ACCOUNT = "01234567"
PARENT = "Assets:Broker:Plan"
INCOME = "Income:Plan:Distributions"
MAPPINGS = ([(ACCOUNT, PARENT, INCOME)], [("ABC", "ETFs:ABC")])
CON = ["March 1, 2026", "Deposits & Contributions", "", "", "", "",
       "March 3, 2026", ACCOUNT, "250.00", "CAD", "CON - CONTRIBUTION"]
BUY = ["March 3, 2026", "Buy", "ABC", "Example, fund", "10", "20.01",
       "March 4, 2026", ACCOUNT, "-200.10", "CAD", "Example fund"]
DIST = ["April 1, 2026", "Distribution", "ABC", "Example, fund", "", "2.27",
        "April 1, 2026", ACCOUNT, "22.74", "CAD", "DIST ON 10 SHS"]
REI = ["April 1, 2026", "Dividends", "ABC", "Example, fund", "1", "",
       "April 1, 2026", ACCOUNT, "-20.55", "CAD", "REI - ABC REINV@C$20.5468 REC 03/20/26"]


def activity(path, rows, account=ACCOUNT):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
        writer.writerows([["Activity Export as of today"], [], [f"Account: {account} - TFSA"],
                          [], ["Trades this month: 0"], [], [f"{len(rows)} Activities"], [],
                          di.HEADER, *rows, [], ["Disclaimers"], ["This, is ignored."]])
    return path


class BrokerageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "one.CSV"
        self.other = self.root / "two.csv"
        self.output = self.root / "out.csv"
        self.enterContext(patch.multiple(app, CONFIG_ERROR="", CASH_SUFFIX="Cash", DIRECT_ROWS=MAPPINGS))

    def test_complete_export(self):
        activity(self.path, [REI, DIST, BUY, CON])
        raw = self.path.read_bytes().replace(b'"Example fund"', b'"Example fund "ISSUER CONNECTED TO RBC INC.""')
        self.path.write_bytes(raw)
        batch = app.process_files([self.path])
        self.assertFalse(batch.errors)
        self.assertEqual([r["Action"] for r in batch.rows], ["Buy", "Distribution", "Reinvest"])
        self.assertEqual({r["Account"]: r["Change"] for r in batch.checks},
                         {PARENT + ":Cash": Decimal("52.09"), PARENT + ":ETFs:ABC": 11})
        self.assertEqual(batch.contributions[0]["Settlement Date"], "2026-03-03")
        self.assertEqual(batch.contributions[0]["Date"], "2026-03-01")
        batch.save(self.output)
        with self.output.open() as stream:
            buy, distribution, reinvestment = csv.DictReader(stream)
        self.assertEqual(buy["Date"], "2026-03-03")
        self.assertEqual(buy["Description"], "RBC DI ABC Buy (Plan)")
        self.assertIn("Settlement date 2026-03-04", buy["Notes"])
        self.assertIn('"ISSUER CONNECTED TO RBC INC."', buy["Notes"])
        self.assertEqual(buy["Memo"], "ABC — Example, fund")
        self.assertIn("10 ABC", buy["Transfer Memo"])
        self.assertEqual(buy["Amount"], "10")
        self.assertEqual(buy["Value"], "200.10")
        self.assertEqual(distribution["Transfer Account"], INCOME)
        self.assertEqual(distribution["Amount"], "22.74")
        self.assertEqual(distribution["Account"], PARENT + ":Cash")
        self.assertEqual(distribution["Price"], "")
        self.assertIn("2.27 per unit", distribution["Notes"])
        self.assertIn("DIST ON 10 SHS", distribution["Notes"])
        self.assertIn("ABC", distribution["Transfer Memo"])
        self.assertEqual(reinvestment["Transfer Account"], PARENT + ":Cash")
        self.assertEqual(reinvestment["Account"], PARENT + ":ETFs:ABC")
        self.assertEqual(reinvestment["Amount"], "1")
        self.assertEqual(reinvestment["Price"], "20.5468")
        self.assertEqual(reinvestment["Value"], "20.55")
        self.assertIn("REINV@C$20.5468 REC 03/20/26", reinvestment["Notes"])
        self.assertEqual(reinvestment["Description"], "RBC DI ABC Reinvest (Plan)")
        self.assertNotIn(ACCOUNT, self.output.read_text())
        batch.save(self.other, report=True)
        self.assertIn("Contribution", self.other.read_text())
        for dest in (self.path, self.root / "alias.csv"):
            if dest != self.path:
                dest.symlink_to(self.path)
            with self.assertRaises(ValueError):
                batch.save(dest, report=True)
        self.assertEqual(self.path.read_bytes(), raw)

    def test_different_source_annotations_do_not_duplicate_a_trade(self):
        changed = BUY.copy()
        changed[3], changed[10] = "Renamed fund", "Updated disclosure"
        first = activity(self.root / f"Activity {ACCOUNT}, March.csv", [BUY])
        other = activity(self.other, [changed])
        batch = app.process_files([first, other])
        self.assertEqual((len(batch.rows), batch.duplicates), (1, 1))
        batch.save(self.output)
        self.assertNotIn(ACCOUNT, self.output.read_text())
        self.assertIn("Activity [account], March.csv", self.output.read_text())

    def test_bad_input_never_exports_partial_account(self):
        for row, col, value in [(BUY, 1, "Sell"), (BUY, 2, "NEW"), (BUY, 4, "0"),
                                (BUY, 8, "-210.05"), (BUY, 9, "USD"), (BUY, 0, "Feb 12"),
                                (BUY, 7, "12345678"), (BUY, 8, "NaN"), (BUY, 8, "200.10"),
                                (DIST, 4, "1"), (DIST, 8, "-3"), (CON, 10, "TRANSFER"),
                                (REI, 10, "CASH"), (REI, 8, "-20.56")]:
            with self.subTest(value=value):
                broken = row.copy()
                broken[col] = value
                activity(self.path, [DIST, broken])
                batch = app.process_files([self.path])
                self.assertIn("Line ", batch.errors[self.path])
                self.assertFalse(batch.rows or batch.excluded)
                with self.assertRaises(ValueError):
                    batch.save(self.output)
        for rows in ([REI], [DIST, REI, REI], [BUY[:-1]]):
            self.assertTrue(app.process_files([activity(self.path, rows)]).errors)

    def test_duplicates_do_not_drop_identical_fills_or_persist(self):
        activity(self.path, [BUY, BUY, CON])
        activity(self.other, [BUY, BUY, DIST, CON])
        batch = app.process_files([self.other, self.path])
        self.assertEqual(len(batch.rows), 3)
        self.assertEqual(len(batch.contributions), 1)
        self.assertEqual(batch.duplicates, 3)
        self.assertEqual(len(app.process_files([self.other]).rows), 3)

    def test_same_etf_in_two_portfolios_uses_separate_assets_and_income(self):
        second = ("12345678", "Assets:Other", "Income:Other")
        activity(self.path, [BUY, DIST])
        other_rows = [row[:7] + [second[0]] + row[8:] for row in (BUY, DIST)]
        activity(self.other, other_rows, second[0])
        with patch.object(app, "DIRECT_ROWS", (MAPPINGS[0] + [second], MAPPINGS[1])):
            batch = app.process_files([self.path, self.other])
        self.assertFalse(batch.errors or batch.excluded)
        self.assertEqual(len(batch.rows), 4)
        self.assertEqual({(r["Account"], r["Transfer Account"]) for r in batch.rows}, {
            (PARENT + ":Cash", INCOME), (PARENT + ":ETFs:ABC", PARENT + ":Cash"),
            ("Assets:Other:Cash", "Income:Other"), ("Assets:Other:ETFs:ABC", "Assets:Other:Cash"),
        })

    def test_conflicting_reinvestment_price_is_flagged(self):
        conflict = REI.copy()
        conflict[5] = "10.10"
        batch = app.process_files([activity(self.path, [DIST, conflict])])
        self.assertIn("Conflicting", batch.errors[self.path])
        self.assertFalse(batch.rows)

    def test_invalid_count_unsupported_table_and_mixed_inputs(self):
        activity(self.path, [BUY])
        self.path.write_text(self.path.read_text().replace("1 Activities", "2 Activities"))
        activity(self.other, [BUY])
        batch = app.process_files([self.path, self.other])
        self.assertEqual(len(batch.rows), 1)
        self.assertEqual(batch.duplicates, 0)
        with self.assertRaises(ValueError):
            batch.save(self.output)
        self.assertTrue(app.process_files([self.other, self.root / "a.pdf"]).errors)
        self.path.write_text("Other,CSV\n")
        self.assertTrue(app.process_files([self.path]).errors)
        self.assertTrue(app.process_files([activity(self.path, [BUY], "12345678")]).errors)

    def test_cli(self):
        activity(self.path, [CON, BUY])
        with patch("sys.stdout", new_callable=io.StringIO) as log:
            self.assertEqual(app.main(["-o", str(self.output), str(self.path)]), 0)
            self.assertIn("Verify in chequing", log.getvalue())
            self.assertNotIn("balances matched", log.getvalue())
        self.assertEqual(len(self.output.read_text().splitlines()), 2)

    def test_brokerage_settings_round_trip_without_pdf_accounts(self):
        path = self.root / "test.ini"
        draft = Settings(path, lambda config: None)
        draft.broker_accounts, draft.etfs = MAPPINGS
        draft.save()
        backup = self.root / "backup.ini"
        draft.backup(backup)
        draft.etfs = [("XYZ", "ETFs:XYZ")]
        draft.save()
        self.assertEqual(Settings(path, None).etfs, draft.etfs)
        restored = draft.restore(backup)
        restored.save()
        self.assertEqual(direct_rows(app.load_config(path)), MAPPINGS)
        self.assertEqual(path.read_bytes(), backup.read_bytes())
        for field, rows in [("broker_accounts", [(ACCOUNT, PARENT, PARENT + ":Cash")]),
                            ("broker_accounts", MAPPINGS[0] * 2), ("etfs", [("ABC", "Cash")]),
                            ("etfs", [("ABC", "ETFs:ABC"), ("abc", "ETFs:XYZ")])]:
            bad = Settings(path, None)
            setattr(bad, field, rows)
            with self.assertRaises(InvalidSetting):
                bad.save()
