"""Check GnuCash journal entries independently of GnuCash or a personal book."""

import csv
import io
import tempfile
import unittest
from collections import Counter
from decimal import Decimal as D
from itertools import groupby
from pathlib import Path
from unittest.mock import patch

from src import extract_rbc_activity as app
from tests.test_direct_investing import (
    ACCOUNT, BUY, CON, DIST, INCOME, MAPPINGS, PARENT, REI, activity,
)
from tests.test_extract_rbc_activity import BUY as FUND_BUY, mutual, parse, savings
from tests.test_sun_life import SETTINGS, WEB

CASH = PARENT + ":Cash"
ETF = PARENT + ":ETFs:ABC"


class MultiSplitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "multi.csv"
        example = app.load_config(app.PROJECT_ROOT / "config/config.example.ini")
        self.enterContext(patch.multiple(
            app, CONFIG_ERROR="", CASH_SUFFIX="Cash", DIRECT_ROWS=MAPPINGS, SUN_SETTINGS=SETTINGS,
            ACCOUNT_MAP={"123456789": "Assets:Test"}, ACTION_MAP=dict(example["actions"]),
            FUND_GRANTS=True, RESP_GRANT="Income:Grant", GRANT_ACCOUNTS={},
        ))

    def broker(self, *rows):
        return app.process_files([activity(self.root / "activity.csv", rows)])

    def groups(self, batch):
        self.assertFalse(batch.errors)
        batch.save(self.output, multi_split=True)
        with self.output.open(newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            self.assertEqual(reader.fieldnames, [
                "Transaction ID", "Date", "Description", "Action", "Value", "Price",
                "Amount", "Account", "Notes", "Memo", "Transaction Commodity",
            ])
            rows = list(reader)
        groups = [list(g) for _, g in groupby(rows, lambda r: r["Transaction ID"])]
        self.assertEqual(len(groups), len({r["Transaction ID"] for r in rows}))
        expected, actual = Counter(), Counter()
        for source in batch.rows:
            row = app.import_row(source)
            expected[row["Account"]] += row["Amount"]
            expected[row["Transfer Account"]] -= row["Value"]
        for group in groups:
            self.assertGreaterEqual(len(group), 2)
            self.assertEqual(sum(D(r["Value"]) for r in group), 0)
            for key in ("Description", "Date", "Notes", "Transaction ID"):
                self.assertTrue(group[0][key])
                self.assertEqual(len({r[key] for r in group}), 1)
            for row in group:
                self.assertEqual(row["Transaction Commodity"], "CAD")
                actual[row["Account"]] += D(row["Amount"])
        self.assertEqual(expected, actual)
        return groups

    def test_partial_reinvestment_counts_income_once(self):
        batch = self.broker(REI, DIST, BUY, CON)
        buy, payout = self.groups(batch)
        self.assertEqual([r["Account"] for r in buy], [ETF, CASH])
        self.assertEqual([r["Value"] for r in buy], ["200.10", "-200.10"])
        self.assertEqual([r["Account"] for r in payout], [ETF, CASH, INCOME])
        self.assertEqual([r["Amount"] for r in payout], ["1", "2.19", "-22.74"])
        self.assertEqual([r["Value"] for r in payout], ["20.55", "2.19", "-22.74"])
        self.assertEqual(payout[0]["Price"], "20.5468")
        self.assertEqual(payout[0]["Description"], "RBC DI ABC Distribution (Plan)")
        self.assertIn("RBC DI ABC Reinvest (Plan)", payout[0]["Notes"])
        self.assertIn("REINV@C$20.5468", payout[0]["Notes"])
        self.assertIn("DIST ON 10 SHS", payout[0]["Notes"])
        self.assertNotIn(ACCOUNT, self.output.read_text())
        self.assertEqual(len(batch.contributions), 1)

    def test_cash_only_links_holding_without_changing_units_or_cost(self):
        payout, = self.groups(self.broker(DIST))
        self.assertEqual([r["Account"] for r in payout], [CASH, INCOME, ETF])
        self.assertEqual([r["Value"] for r in payout], ["22.74", "-22.74", "0"])
        self.assertEqual(payout[-1]["Amount"], "0")
        self.assertEqual(payout[-1]["Price"], "")

    def test_repeated_fills_full_reinvestment_and_overlaps(self):
        full = DIST.copy()
        full[8] = "41.10"
        rows = [REI, BUY, REI, full, BUY]
        batch = app.process_files([activity(self.root / name, rows) for name in ("a.csv", "b.csv")])
        one, two, payout = self.groups(batch)
        self.assertEqual(batch.duplicates, 5)
        self.assertNotEqual(one[0]["Transaction ID"], two[0]["Transaction ID"])
        self.assertEqual([r["Account"] for r in payout], [ETF, ETF, INCOME])
        self.assertEqual([r["Value"] for r in payout], ["20.55", "20.55", "-41.10"])

    def test_multiple_payouts_keep_each_income_split(self):
        first, second = self.groups(self.broker(DIST, DIST))
        self.assertEqual(first[0]["Value"], second[0]["Value"])
        payout, = self.groups(self.broker(DIST, DIST, REI))
        self.assertEqual([r["Value"] for r in payout], ["20.55", "24.93", "-22.74", "-22.74"])

    def test_holding_and_portfolio_both_isolate_same_day_payouts(self):
        alt = ("98765432", "Assets:Other", "Income:Other")
        other = DIST.copy()
        other[2] = "DEF"
        maps = (MAPPINGS[0] + [alt], MAPPINGS[1] + [("DEF", "Funds:Different name")])
        with patch.object(app, "DIRECT_ROWS", maps):
            batch = app.process_files([
                activity(self.root / "a.csv", [REI, DIST, other]),
                activity(self.root / "b.csv", [DIST[:7] + [alt[0]] + DIST[8:]], alt[0]),
            ])
        groups = self.groups(batch)
        self.assertEqual({tuple(r["Account"] for r in g) for g in groups}, {
            (ETF, CASH, INCOME),
            (CASH, INCOME, PARENT + ":Funds:Different name"),
            ("Assets:Other:Cash", "Income:Other", "Assets:Other:ETFs:ABC"),
        })

    def test_disagreeing_overlaps_block_export(self):
        batch = app.process_files([activity(self.root / "a.csv", [DIST]),
                                   activity(self.root / "b.csv", [BUY, DIST, REI])])
        self.assertIn("differs", batch.errors[self.root / "b.csv"])
        self.assertEqual(len(batch.rows), 1)
        with self.assertRaises(ValueError):
            batch.save(self.output, multi_split=True)
        self.assertFalse(self.output.exists())

    def test_grant_pair_savings_and_negative_amount(self):
        text = mutual(FUND_BUY.replace("Contribution", "Grant - 01")) + "\n" + savings()
        with patch.object(app, "read_statement", return_value=parse(text)):
            batch = app.process_files([self.root / "test.pdf"])
        purchase, grant, deposit, withdrawal = self.groups(batch)
        self.assertEqual(purchase[0]["Description"], grant[0]["Description"])
        self.assertEqual(purchase[0]["Amount"], "8.000")
        self.assertEqual(grant[1]["Account"], "Income:Grant")
        self.assertEqual(deposit[0]["Value"], "100.00")
        self.assertEqual([r["Amount"] for r in withdrawal], ["-200.00", "200.00"])

    def test_sun_life_funding_and_purchase_are_distinct(self):
        source = self.root / "web.csv"
        source.write_text(WEB)
        batch = app.process_files([source], website=True)
        groups = self.groups(batch)
        self.assertEqual([g[0]["Action"] for g in groups], ["Deposit", "Buy"] * 2)
        self.assertEqual(groups[1][1]["Memo"], batch.rows[1]["Transfer Memo"])
        for opts in [dict(report=True), dict(prices=True)]:
            with self.assertRaisesRegex(ValueError, "transaction exports"):
                batch.save(self.output, multi_split=True, **opts)

    def test_cli_layout_and_validation(self):
        path = activity(self.root / "activity.csv", [DIST, REI])
        with patch("sys.stdout", new_callable=io.StringIO) as log:
            self.assertEqual(app.main(["--multi-split", "-o", str(self.output), str(path)]), 0)
            self.assertIn("3 splits", log.getvalue())
        self.assertTrue(self.output.read_text().startswith("Transaction ID,Date,"))
        with patch("sys.stderr", new_callable=io.StringIO), self.assertRaises(SystemExit):
            app.main(["--multi-split", "--check", str(path)])
