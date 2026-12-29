"""Fictional statement histories only. No live account data or connections."""

import csv
import io
import tempfile
import unittest
from contextlib import nullcontext, redirect_stdout, redirect_stderr
from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src import extract_rbc_activity as app, performance as perf
from tests.test_extract_rbc_activity import ACCOUNT, BUY, CLOSE, FUND, FUNDS, OPEN, SAVINGS
from tests.test_sun_life import CLEAN, SETTINGS
from tests.test_sun_statements import statement


def example():
    return "\n".join([ACCOUNT, "January 1, 2025 to December 31, 2025",
                      "Beginningaccountvalue 250.00", "Amountin 200.00 200.00", "Amountout",
                      "Changeinthevalueofyouraccount 90.00",
                      "ValueofyouraccountonDecember31,2025 $540.00", FUNDS, FUND, OPEN, BUY,
                      CLOSE.replace("Mar 31", "Dec 31")])


def pdf(text):
    return nullcontext(SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: text)]))


class Returns(unittest.TestCase):
    def test_day_count_concurrent_deposits_withdrawals_and_loss(self):
        d1, d2, d3 = date(2023, 1, 1), date(2024, 1, 1), date(2025, 1, 1)
        def rate(*cash):
            return float(perf.xirr([(d, D(v)) for d, v in cash]))
        self.assertAlmostEqual(rate((d2, 110), (d1, -40), (d1, -60)), .1)
        self.assertAlmostEqual(rate((d1, -100), (d2, 80)), -.2)
        self.assertAlmostEqual(rate((d2, -100), (d3, 110)), 1.1**(365/366)-1)
        self.assertAlmostEqual(rate((d1, -100), (d2, 10), (d3, 90)), 0)
        # A withdrawal followed by another deposit with a unique root.
        self.assertAlmostEqual(rate((d1, -100), (d2, 10), (d3, -10),
                                    (date(2026, 1, 1), 100)), 0)
        self.assertEqual(perf.years_before(date(2024, 2, 29), 1), date(2023, 2, 28))

    def test_no_fabricated_rates(self):
        for cash in ([], [-1, -2], [5, 7], [-100, 230, -132, 1]):
            with self.subTest(cash=cash), self.assertRaises(ValueError):
                perf.xirr([(date(2021+i, 1, 1), D(v)) for i, v in enumerate(cash)])
        day = date(2025, 1, 1)
        with self.assertRaises(ValueError):
            perf.xirr([(day, D(-100)), (day, D(110))])

    def test_trailing_returns_history_and_gaps(self):
        periods = [perf.Period(date(y-1, 12, 31), date(y, 12, 31), D(100+y-2020),
                               D(101+y-2020), (), "fund.pdf") for y in range(2020, 2026)]
        rows = perf.Portfolio("Test", periods).returns[periods[-1].end]
        self.assertTrue(all(r["Status"] == "OK" for r in rows))
        self.assertEqual([r["Growth"] for r in rows], [1, 3, 5, 6])
        gap = perf.Portfolio("Test", periods[:3] + periods[4:]).returns[periods[-1].end]
        self.assertIn("XIRR %", gap[0])
        self.assertNotIn("XIRR %", gap[1])
        self.assertIn("Missing statements", gap[-1]["Details"])
        changed = replace(periods[-1], opening=D(200))
        result = perf.measure(periods[:-1]+[changed], "Since start", periods[0].start)
        self.assertIn("disagree", result["Details"])

    def test_grants_vs_personal_and_reinvestment(self):
        start, end = date(2024, 12, 31), date(2025, 12, 31)
        events = tuple(perf.Event(date(2025, 6, 1), category, D(v), "") for category, v in
                       [("Personal", 25), ("Federal", 5), ("Quebec", 3), ("Reinvested", 10)])
        p = perf.Period(start, end, D(100), D(150), events, "a.pdf")
        r = perf.measure([p], "1 year", start)
        self.assertEqual((r["Personal"], r["Grants"], r["Reinvested"], r["Growth"]), (25, 8, 10, 17))
        self.assertEqual(r["Other growth"], 7)
        self.assertEqual((r["Reinvested share %"], r["Other growth share %"]), (D("58.82"), D("41.18")))
        self.assertGreater(r["With grants %"], r["XIRR %"])
        self.assertEqual(r["XIRR %"], perf.measure([replace(p, events=events[:-1])], "", start)["XIRR %"])

    def test_composition_excludes_withdrawals_and_handles_losses_and_zero(self):
        start, end = date(2024, 12, 31), date(2025, 12, 31)
        events = (perf.Event(date(2025, 6, 30), "Withdrawals", D(10), "Withdrawal"),
                  perf.Event(end, "Reinvested", D(5), "Income reinvested"))
        for closing, other, share in [(80, -15, None), (90, -5, None), (93, -2, None),
                                      (95, 0, D(100)), (105, 10, D("33.33"))]:
            p = perf.Period(start, end, D(100), D(closing), events, "a.pdf")
            row = perf.measure([p], "1 year", start)
            self.assertEqual(row["Other growth"], other)
            self.assertEqual(row.get("Reinvested share %"), share)
            if share is None:
                self.assertNotIn("Other growth share %", row)
            else:
                self.assertEqual(row["Other growth share %"] + share, 100)


class MissingQuarter(unittest.TestCase):
    def setUp(self):
        self.start = date(2024, 12, 31)
        self.before = perf.Period(
            self.start, date(2025, 6, 30), D(100), D(125),
            (perf.Event(date(2025, 2, 1), "Personal", D(20), "Contribution"),),
            "first.pdf", ytd=perf.YearTotals(D(100), D(20), D(0)))
        self.after = perf.Period(
            date(2025, 9, 30), date(2025, 12, 31), D(130), D(143),
            (perf.Event(date(2025, 10, 10), "Personal", D(10), "Contribution"),
             perf.Event(date(2025, 12, 20), "Reinvested", D(2), "Income reinvested")),
            "last.pdf", ytd=perf.YearTotals(D(100), D(30), D(0)))

    def test_verified_gap_keeps_growth_and_xirr_without_inventing_activity(self):
        from src.performance_view import chart_data
        pf = perf.Portfolio("RRSP", [self.before, self.after])
        row = pf.returns[self.after.end][0]
        self.assertEqual((row["Personal"], row["Growth"], row["Reinvested"]), (30, 13, 2))
        self.assertEqual(row["Status"], "Review")
        self.assertNotIn("Other growth", row)
        self.assertNotIn("Reinvested share %", row)
        self.assertIn("2025-07-01 to 2025-09-30", row["Details"])
        complete = perf.Period(self.before.end, self.after.start, D(125), D(130), (), "missing.pdf")
        full = perf.measure([self.before, complete, self.after], "1 year", self.start)
        self.assertEqual(row["XIRR %"], full["XIRR %"])
        self.assertEqual(sum(r["Period"] == "Statement" for r in pf.rows()), 2)
        self.assertEqual(sum(r["Period"] == "Activity" for r in pf.rows()), 3)
        series, = chart_data(pf, self.after.end, False)
        self.assertEqual(series[-2:], [(self.after.start, 130, 120), (self.after.end, 143, 130)])

    def test_unverified_gap_remains_unavailable_even_for_offsetting_flows(self):
        for after in (replace(self.after, ytd=None),
                      replace(self.after, ytd=perf.YearTotals(D(100), D(40), D(10))),
                      replace(self.after, ytd=perf.YearTotals(D(100), D(40), D(0))),
                      replace(self.after, ytd=perf.YearTotals(D(101), D(30), D(0))),
                      replace(self.after, start=date(2026, 9, 30), end=date(2026, 12, 31))):
            row = perf.measure([self.before, after], "Since start", self.start)
            self.assertNotIn("XIRR %", row)
            self.assertIn("Missing statements", row["Details"])

    def test_matching_units_and_costs_allow_estimate_until_statement_arrives(self):
        from src.performance_report import Composition
        funds = (("RBF101", D(5), D(75)), ("RBF202", D(3), D(30)))
        before = replace(self.before, closing_funds=funds)
        after = replace(self.after, opening_funds=funds, ytd=before.ytd, events=self.after.events[1:])
        row = perf.measure([before, after], "1 year", self.start)
        self.assertEqual((row["Growth composition"], row["Status"]), ("Estimated", "Review"))
        self.assertEqual((row["Growth"], row["Reinvested"], row["Other growth"]), (23, 2, 21))
        self.assertEqual(row["Reinvested share %"], D("8.70"))
        self.assertIn("Estimated split", Composition([row], False).describe())
        self.assertIn("1 year *", Composition([row], False).describe())
        actual = perf.Period(before.end, after.start, before.closing, after.opening,
                             (perf.Event(date(2025, 8, 1), "Reinvested", D(1), "Reinvested"),), "added.pdf")
        full = perf.measure([before, actual, after], "1 year", self.start)
        self.assertEqual((full["Growth composition"], full["Status"]), ("From statements", "OK"))
        self.assertEqual((full["Reinvested"], full["Other growth"]), (3, 20))
        self.assertEqual(full["XIRR %"], row["XIRR %"])
        self.assertNotIn("Estimated", Composition([full], False).describe())

    def test_component_estimate_requires_each_fund_and_only_one_missing_quarter(self):
        funds = (("RBF101", D(5), D(75)), ("RBF202", D(3), D(30)))
        before = replace(self.before, closing_funds=funds)
        after = replace(self.after, opening_funds=funds, ytd=before.ytd, events=self.after.events[1:])
        for opening in ((), funds[:1], (("RBF101", D(6), D(75)), funds[1]),
                        (("RBF101", D(5), D(74)), ("RBF202", D(3), D(31)))):
            row = perf.measure([before, replace(after, opening_funds=opening)], "1 year", self.start)
            self.assertIn("XIRR %", row)
            self.assertNotIn("Other growth", row)
        earlier = replace(before, end=date(2025, 3, 31))
        self.assertNotIn("Other growth", perf.measure([earlier, after], "1 year", self.start))
        withdrawal = replace(after, ytd=perf.YearTotals(D(100), D(21), D(1)))
        self.assertNotIn("Growth", perf.measure([before, withdrawal], "1 year", self.start))

    def test_fund_detail_costs_are_checked_per_fund_and_against_totals(self):
        text = "\n".join(["Your investment details with Royal Mutual Funds Inc.", "Yourunit BookCost",
                          "Example(RBF101)", "11.0000 10.000 12.0000 120.00 110.00",
                          "Example(RBF202)", "20.0000 2.000 25.0000 50.00 40.00",
                          "Total $170.00 $150.00", "Your investment activity with Royal Mutual Funds Inc."])
        positions = [app.Position("a.pdf", "", "RBF101", "Example", D(9), D(10),
                                  closing_value=D(120), records=[{"Value": D(10)}]),
                     app.Position("a.pdf", "", "RBF202", "Example", D(2), D(2), closing_value=D(50))]
        initial, final = perf.rbc_fund_balances([text], positions, True)
        self.assertEqual(initial, (("RBF101", 9, 100), ("RBF202", 2, 40)))
        self.assertEqual(final, (("RBF101", 10, 110), ("RBF202", 2, 40)))
        for bad in [text.replace("$150.00", "$151.00"), text.replace("10.000 ", "11.000 "),
                    text.replace("RBF101", "RBF202"), text.replace("50.00 40.00", "49.00 40.00"),
                    text.replace("110.00", "unknown")]:
            self.assertEqual(perf.rbc_fund_balances([bad], positions, True), ((), ()))
        self.assertFalse(perf.rbc_fund_balances([text], positions, False)[0])
        positions[0].capital_returns.append(("2025-12-01", D(1)))
        self.assertFalse(perf.rbc_fund_balances([text], positions, True)[0])

    def test_account_columns_distinguish_blank_quarter_from_year_and_lifetime(self):
        # The extracted text looks like "Amountin 20.00 900.00" even though
        # the current period cell is empty. Only the column positions tell us.
        rows = [("", "Thisperiod($)", "Year-to-date($)", "Since"),
                ("Beginningaccountvalue", "130.00", "100.00", ""),
                ("Amountin", "", "20.00", "900.00"),
                ("Amountout", "", "", "-800.00"),
                ("Changeinthevalueofyouraccount", "13.00", "23.00", "43.00"),
                ("ValueofyouraccountonDecember31,2025", "$143.00", "$143.00", "$143.00")]
        words = [{"text": cell, "x1": 160 + i*100, "top": j*16}
                 for j, row in enumerate(rows) for i, cell in enumerate(row) if cell]
        p = replace(self.after, events=(), ytd=None)
        self.assertEqual(perf.rbc_year_totals(words, p), self.before.ytd)
        for bad in ([w for w in words if w["text"] != "Amountout"],
                    [dict(w, text="24.00") if w["text"] == "23.00" else w for w in words],
                    [dict(w, x1=300) if w["text"] == "20.00" else w for w in words],
                    words + [dict(words[-2])]):
            self.assertIsNone(perf.rbc_year_totals(bad, p))


class PerformanceBatch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.one = self.folder / "one.pdf"
        self.two = self.folder / "two.pdf"
        self.csv = self.folder / "web.csv"
        self.csv.write_text(CLEAN)
        self.out = self.folder / "review.csv"
        self.inputs = {self.one: example(), self.two: example()}
        self.enterContext(patch.multiple(
            app, CONFIG_ERROR="", ACCOUNT_MAP={"123456789": "Assets:Test", "987654321": "Assets:Other"},
            SUN_SETTINGS=SETTINGS, CASH_SUFFIX="Cash", GRANT_ACCOUNTS={}, RESP_GRANT="Income:Grants",
            ACTION_MAP=dict(app.load_config(app.PROJECT_ROOT / "config/config.example.ini")["actions"])))
        self.enterContext(patch.object(perf.pdfplumber, "open", side_effect=lambda p: pdf(self.inputs[p])))

    def rbc(self, *paths):
        return app.process_files(paths or [self.one], performance="rbc")

    def test_rbc_uses_market_values_and_report_only(self):
        b = self.rbc(self.one, self.two)
        self.assertFalse(b.errors or b.rows or b.prices)
        self.assertEqual(b.duplicates, 1)
        r = b.portfolios[0].returns[date(2025, 12, 31)][0]
        self.assertEqual((r["Personal"], r["Growth"], r["Opening"], r["Closing"]), (200, 90, 250, 540))
        self.assertEqual(r["XIRR %"], perf.percent([(date(2024, 12, 31), D(-250)),
                                                   (date(2025, 1, 10), D(-200)),
                                                   (date(2025, 12, 31), D(540))]))
        b.save(self.out, report=True)
        with self.out.open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(next(r["Cash flow"] for r in rows if r["Period"] == "Activity"), "-200.00")
        for options in ({}, {"multi_split": True}, {"prices": True}, {"allow_partial": True}):
            with self.assertRaises(ValueError):
                b.save(self.out, **options)
        with self.assertRaises(ValueError):
            self.rbc(self.csv).save(self.csv, report=True)

    def test_no_merging_between_portfolios_or_conflicts(self):
        self.inputs[self.two] = example().replace("123456789", "987654321")
        self.assertEqual(len(self.rbc(self.one, self.two).portfolios), 2)
        self.inputs[self.two] = example().replace("Jan10", "Jan20")
        batch = self.rbc(self.one, self.two)
        self.assertTrue(batch.errors)
        self.assertFalse(batch.portfolios)

    def test_invalid_or_incomplete_inputs(self):
        for text in [example().replace("540.00", "450.00", 1), example().replace("90.00", "10.00"),
                     example().replace("Amountin 200", "Amountin 300"), example().replace("Jan10", "Jan00"),
                     example().replace("January 1,", "July 1,"), example().replace("18.000", "19.000"),
                     example().replace("Contribution", "InvestmentSwitch")]:
            self.inputs[self.one] = text
            with self.subTest(text=text):
                b = self.rbc()
                self.assertTrue(b.errors)
                self.assertEqual(b.portfolios, [])
        self.assertTrue(self.rbc(self.csv).errors)
        with self.assertRaises(ValueError):
            app.process_files([self.one], mortgage=True, performance="rbc")

    def test_internal_switch_and_income_do_not_count_as_deposits(self):
        self.inputs[self.one] = example().replace("Contribution", "InvestmentSwitch").replace(
            "Beginningaccountvalue 250.00", "Beginningaccountvalue 450.00").replace(
            "Amountin 200.00 200.00", "Amountin").replace("90.00", "90.50").replace(
            "$540.00", "$540.50") + "\n" + "\n".join([
                SAVINGS, "OpeningBalance 200.00", "Jan102025 InvestmentSwitch -200.00 0.00",
                "Jun012025 InterestReinvested 0.50 0.50", "Dec312025 ClosingBalance 0.50"])
        b = self.rbc()
        self.assertFalse(b.errors)
        row = b.portfolios[0].returns[date(2025, 12, 31)][0]
        self.assertEqual((row["Growth"], row["Personal"], row["Reinvested"]), (D("90.50"), 0, D(".50")))

    def test_internal_contributions_are_disclosed(self):
        self.inputs[self.one] = example().replace("Contribution", "InternalContribution")
        row = self.rbc().portfolios[0].returns[date(2025, 12, 31)][0]
        self.assertEqual((row["Other inflows"], row["Personal"], row["Grants"]), (200, 0, 0))
        self.assertEqual(row["Status"], "Review")

    def test_sun_dated_cash_required_and_deduplicated(self):
        with patch.object(app.sun_statements, "read_pdf", return_value=statement()):
            b = app.process_files([self.one], performance="sun")
            r = b.portfolios[0].returns[statement().day][-1]
            self.assertNotIn("XIRR %", r)
            self.assertEqual((r["Personal"], r["Employer"], r["Growth"]), (100, 50, -6))
            self.assertNotIn("Reinvested", r)
            second = self.folder / "copy.csv"
            second.write_text(CLEAN)
            b = app.process_files([self.one, self.csv, second], performance="sun")
            self.assertEqual(b.duplicates, 2)
            self.assertEqual(len(b.portfolios[0].periods[0].events), 2)
            self.assertIn("XIRR %", b.portfolios[0].returns[statement().day][-1])
            self.assertFalse(b.rows or b.prices)
            b.save(self.out, report=True)
            second.write_text(CLEAN.replace("100.00", "102.00"))
            b = app.process_files([self.one, second], performance="sun")
            self.assertNotIn("XIRR %", b.portfolios[0].returns[statement().day][-1])

    def test_sun_unit_variance_preserves_verified_cash_and_flags_review(self):
        with patch.object(app.sun_statements, "read_pdf", return_value=replace(statement(), units=D("7"))):
            b = app.process_files([self.one, self.csv], performance="sun")
        r = b.portfolios[0].returns[statement().day][-1]
        self.assertIn("XIRR %", r)
        self.assertEqual(r["Status"], "Review")
        self.assertIn("unit", r["Details"])

    def test_cli_performance_rejects_import_output(self):
        args = ["--performance", "rbc", str(self.one)]
        with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit):
                app.main(args + ["-o", str(self.out)])
            self.assertFalse(self.out.exists())
            self.assertEqual(app.main(args + ["--report", str(self.out)]), 0)
            self.assertTrue(self.out.is_file())
