"""Run with python -m unittest. Fixtures use invented accounts and transactions."""

import csv
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from src import extract_rbc_activity as app


ACCOUNT = "Your account number\n123456789"
FUNDS = "Your investment activity with Royal Mutual Funds Inc."
SAVINGS = "Your savings deposit activity\nRBC Savings Deposit"
FUND = "Example Portfolio (RBF1234)"
BUY = "Jan102025 Contribution 200.00 25.0000 8.000 18.000 450.00"
OPEN = "Opening Balance 25.0000 10.000 250.00"
CLOSE = "Mar 31 2025 Closing Balance 30.0000 18.000 540.00"
DEPOSIT = "Jan 10 2025 Contribution 100.00 1,100.00"


def mutual(trade=BUY):
    return "\n".join([FUNDS, FUND, OPEN, trade, CLOSE])


def savings():
    return "\n".join([
        SAVINGS, "OpeningBalance 1,000.00", DEPOSIT,
        "Jan112025 Withdrawal -200.00 900.00", "Mar312025 ClosingBalance 900.00",
    ])


def parse(text, source="a.pdf", *more):
    return app.parse_pages([ACCOUNT + "\n" + text, *more], source)


class ExtractorTests(unittest.TestCase):
    def setUp(self):
        accounts = {"123456789": "Assets:Test", "987654321": "Assets:Other"}
        example = app.load_config(app.PROJECT_ROOT / "config" / "config.example.ini")
        for key, value in {
            "ACCOUNT_MAP": accounts, "REINVEST_TRANSFER_ACCOUNT": "Income:Test",
            "INTEREST_TRANSFER_ACCOUNT": "Income:Savings interest",
            "CASH_SUFFIX": "Cash", "RESP_GRANT": "Income:Grant",
            "GRANT_ACCOUNTS": {},
            "ACTION_MAP": dict(example["actions"]), "FUND_GRANTS": True, "CONFIG_ERROR": "",
        }.items():
            patcher = patch.object(app, key, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_labels_use_the_whole_description(self):
        for text in ("IncomeReinvested", "income REINVESTED", "Dividend Reinvested",
                     "Interest-Reinvested", "Income  Reinvested"):
            with self.subTest(text=text):
                position, = parse(mutual(BUY.replace("Contribution", text)))
                row, = position.records
                self.assertEqual(row["Action"], "Reinvest")
                self.assertEqual(row["Trancfer Account"], "Income:Test")
                self.assertEqual(row["Account"], "Assets:Test:RBF1234")
        self.assertEqual(app.match_action("Investment Switch"), "Withdraw")
        self.assertFalse(app.match_action("NotAContribution"))
        with patch.dict(app.ACTION_MAP, {"Contribution - Employer": "Employer"}):
            self.assertEqual(app.match_action("Contribution-Employer"), "Employer")

    def test_savings_and_funds_in_either_order(self):
        for sections in [(mutual(), savings()), (savings(), mutual())]:
            with self.subTest(sections=sections):
                positions = parse("\n".join(sections))
                self.assertEqual(len(positions), 2)
                for position in positions:
                    rows, report = app.reconcile(position, {})
                    self.assertEqual(report["Status"], "OK")
                    self.assertEqual(report["Difference"], 0)
                    if position.code:
                        self.assertEqual(report["Measure"], "Units")
                        self.assertEqual(report["Calculated closing"], 18)
                        self.assertEqual(rows[0]["Amount"], 8)
                        self.assertEqual(rows[0]["Price"], 25)
                    else:
                        self.assertEqual(report["Measure"], "Dollars")
                        self.assertEqual(report["Change"], -100)
                        self.assertEqual(report["Calculated closing"], 900)
                        self.assertEqual(rows[1]["Account"], "Assets:Test:SavingsDeposit")
                        self.assertEqual(rows[1]["Value"], -200)
                        self.assertEqual(rows[1]["Amount"], "")

    def test_multiple_funds_with_continuation(self):
        first = mutual().replace("RBF1234", "RBF123")
        page = first + "\n" + FUND + "\n" + OPEN + "\nPage1of2"
        for header in ["", FUNDS + "\n" + FUND + " (continued)\n"]:
            positions = parse(page, "file.pdf", header + BUY + "\n" + CLOSE)
            seen = {}
            accounts = [app.reconcile(p, seen)[0][0]["Account"] for p in positions]
            self.assertEqual(accounts, ["Assets:Test:RBF123", "Assets:Test:RBF1234"])

    def test_one_gnucash_preset_for_both_formats(self):
        from tests.test_direct_investing import MAPPINGS, BUY as ETF_BUY, activity

        columns = ["Date", "Description", "Action", "Value", "Price", "Amount",
                   "Account", "Transfer Account", "Notes", "Memo", "Transfer Memo",
                   "Transaction Commodity"]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            pdf = root / 'Example, "one".pdf'
            text = mutual(BUY.replace("Contribution", "Grant - 01")) + "\n" + savings()
            with patch.object(app, "read_statement", return_value=parse(text, pdf.name)):
                statements = app.process_files([pdf])
            with patch.object(app, "DIRECT_ROWS", MAPPINGS):
                trades = app.process_files([activity(root / "activity.csv", [ETF_BUY])])
            for batch in (statements, trades):
                self.assertFalse(batch.errors)
                output = root / "transactions.csv"
                batch.save(output)
                with output.open(newline="", encoding="utf-8") as stream:
                    reader = csv.DictReader(stream, strict=True)
                    self.assertEqual(reader.fieldnames, columns)
                    saved = list(reader)
                self.assertEqual([row["Description"] for row in saved],
                                 [row["Description"] for row in batch.rows])
                for row in saved:
                    self.assertEqual(row["Transaction Commodity"], "CAD")
                    self.assertTrue(all(row[key] for key in columns if key != "Price"))
                if batch is statements:
                    buy, grant, deposit, withdrawal = saved
                    self.assertEqual(buy["Description"], f"Grant - 01 src = {pdf.name}")
                    self.assertEqual(buy["Amount"], "8.000")
                    self.assertIn("18.000 units", buy["Notes"])
                    self.assertIn("CAD 450.00", buy["Notes"])
                    self.assertIn("2025-03-31", buy["Notes"])
                    self.assertIn("Example Portfolio", buy["Memo"])
                    self.assertIn("RBF1234", buy["Transfer Memo"])
                    self.assertEqual(grant["Transfer Account"], "Income:Grant")
                    self.assertEqual(grant["Description"], buy["Description"])
                    self.assertNotEqual(grant["Memo"], buy["Memo"])
                    self.assertIn("900.00", withdrawal["Notes"])
                    for movement in (grant, deposit, withdrawal):
                        self.assertEqual(movement["Amount"], movement["Value"])
                        self.assertEqual(movement["Price"], "")
                    self.assertEqual(withdrawal["Amount"], "-200.00")

    def test_missing_or_unrecognized_header_cannot_reuse_previous_fund(self):
        for text in (mutual().replace(FUND, ""), mutual() + "\nExample (RBFbad)\n" + BUY,
                     mutual() + "\nOther (XYZ123)\n" + BUY, mutual() + "\n" + BUY):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse(text)
        with self.assertRaisesRegex(ValueError, "outside"):
            parse(mutual(), "a.pdf", "Unrecognized table\n" + DEPOSIT)

    def test_wrong_or_unusable_accounts_block_export(self):
        with self.assertRaisesRegex(ValueError, "Different account"):
            parse(mutual(), "combined.pdf", "Your account number 987654321\n" + savings())
        with self.assertRaisesRegex(ValueError, "missing from"):
            app.parse_pages(["Your account number 999999999\n" + mutual()], "unknown.pdf")
        for suffix in ("", "RBF1234", ":Cash"):
            with patch.object(app, "CASH_SUFFIX", suffix), self.assertRaises(ValueError):
                parse(mutual())

    def test_invalid_rows_cannot_shift_columns_or_become_cash_entries(self):
        for bad in [
            BUY + " *", BUY + " 123", BUY.replace("25.0000", "oops"),
            BUY.replace("200.00", "2,00.00"), BUY.replace("200.00", "500.00"),
            BUY.replace("200.00", "NaN"), BUY.replace("25.0000", "0"),
            BUY.replace("8.000 ", "-8.000 ", 1), BUY.replace("Jan102025", "Feb302025"),
            BUY.replace("Jan102025", "Jan102026"), BUY.replace("Jan102025", "2025-01-10"),
            BUY.replace("Jan102025 ", ""), BUY.replace("Contribution", "Unknown"),
            BUY.replace("Contribution", "Withdrawal"), BUY.replace(" 8.000", ""),
            "Jan102025 Grant - 01 1.0 1.000 11.000 11.00",
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse(mutual(bad))

    def test_rounding_and_negative_fund_withdrawal(self):
        trade = "Jan102025 Withdrawal -66.40 36.0676 -1.841 8.159 294.28"
        table = mutual(trade).replace(CLOSE, "Mar312025 ClosingBalance 30 8.159 244.77")
        position, = parse(table)
        rows, report = app.reconcile(position, {})
        self.assertEqual(report["Status"], "OK")
        self.assertEqual(rows[0]["Amount"], Decimal("-1.841"))

    def test_grant_pair_is_deduplicated_as_one_event(self):
        for label in ["Grant - 01", "PGQC"]:
            with self.subTest(label=label):
                first = mutual(BUY.replace("Contribution", label))
                second = first.replace(" - ", "-").replace("200.00", "200")
                seen = {}
                rows, report = app.reconcile(parse(first)[0], seen)
                self.assertEqual(len(rows), 2)
                self.assertEqual(rows[0]["Trancfer Account"], "Assets:Test:Cash")
                self.assertEqual(rows[1]["Account"], "Assets:Test:Cash")
                self.assertEqual(rows[1]["Trancfer Account"], "Income:Grant")
                self.assertEqual(report["Transactions"], 1)
                copies, report = app.reconcile(parse(second, "copy.pdf")[0], seen)
                self.assertFalse(copies)
                self.assertEqual(report["Duplicates skipped"], 1)
                self.assertEqual(report["Status"], "OK")

    def test_numbered_grants_only_change_the_funding_leg(self):
        mapping = {"grant01": "Income:Federal:A", "grant02": "Income:Federal:B",
                   "pgqc01": "Income:Quebec:A", "pgqc02": "Income:Quebec:B"}
        with patch.dict(app.GRANT_ACCOUNTS, mapping):
            seen = {}
            for label, account in (("Grant - 01", "Income:Federal:A"), ("Grant-02", "Income:Federal:B"),
                                   ("PGQC - 01", "Income:Quebec:A"), ("pgqc-02", "Income:Quebec:B"),
                                   ("Grant - 03", "Income:Grant"), ("PGQC", "Income:Grant")):
                with self.subTest(label=label):
                    position, = parse(mutual(BUY.replace("Contribution", label)))
                    rows, check = app.reconcile(position, seen)
                    purchase, deposit = rows
                    self.assertEqual(check["Status"], "OK")
                    self.assertEqual(purchase["Trancfer Account"], "Assets:Test:Cash")
                    self.assertEqual(deposit["Account"], "Assets:Test:Cash")
                    self.assertEqual(deposit["Trancfer Account"], account)
                    self.assertEqual(deposit["Value"], purchase["Value"])
                    self.assertEqual(deposit["Date"], purchase["Date"])
            with patch.dict(app.GRANT_ACCOUNTS, {"grant01": "Assets:Test:Cash"}):
                with self.assertRaisesRegex(ValueError, "conflicting"):
                    parse(mutual(BUY.replace("Contribution", "Grant-01")))
                with patch.object(app, "FUND_GRANTS", False):
                    rows, _ = app.reconcile(parse(mutual(BUY.replace("Contribution", "Grant-01")))[0], {})
                    self.assertEqual(len(rows), 1)

    def test_numbered_and_internal_contributions_retain_description_without_grant_deposit(self):
        for label in ("Contribution-01", "Contribution - 02", "InternalContribution", "Internal Contribution"):
            with self.subTest(label=label):
                rows, check = app.reconcile(parse(mutual(BUY.replace("Contribution", label)))[0], {})
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["Action"], "Buy")
                self.assertEqual(rows[0]["Trancfer Account"], "Assets:Test:Cash")
                self.assertTrue(rows[0]["Description"].startswith(label + " src"))
                self.assertEqual(check["Status"], "OK")
        self.assertFalse(app.match_action("Contribution - unknown"))
        self.assertFalse(app.match_action("Contribution -"))

    def test_only_zero_unit_openings_can_omit_total(self):
        text = mutual().replace(OPEN, "OpeningBalance 25.0000 0.000").replace("18.000", "8.000")
        position, = parse(text)
        self.assertEqual(app.reconcile(position, {})[1]["Status"], "OK")
        for malformed in (text.replace("0.000", "1.000"), text.replace("0.000", "bad"),
                          text.replace("8.000 540.00", "8.000")):
            with self.subTest(text=malformed), self.assertRaises(ValueError):
                parse(malformed)

    def test_transfer_in_with_and_without_printed_amount(self):
        rows, check = app.reconcile(parse(savings().replace("Contribution", "TransferIn"))[0], {})
        self.assertEqual(rows[0]["Action"], "Buy")
        self.assertEqual(rows[0]["Value"], 100)
        self.assertEqual(check["Status"], "OK")
        other = "Jan092025 Contribution 25.00 25.0000 1.000 11.000 275.00"
        transfer = "Jan102025 Transfer In 25.0000 7.000 18.000 450.00"
        body = mutual(other + "\n" + transfer)
        for label in ("Transfer In", "TransferIn"):
            text = "Amountin 200.00 500.00 1,200.00\n" + body.replace("Transfer In", label)
            rows, check = app.reconcile(parse(text)[0], {})
            self.assertEqual(rows[1]["Value"], 175)
            self.assertEqual(rows[1]["Amount"], 7)
            self.assertEqual(rows[1]["Price"], 25)
            self.assertIn("verified against Amount in", check["Details"])
            self.assertEqual(check["Status"], "OK")
        for malformed in (body, text.replace("200.00", "199.00"), text.replace("450.00", "449.00"),
                          text.replace("TransferIn", "Contribution")):
            with self.subTest(text=malformed), self.assertRaises(ValueError):
                parse(malformed)

    def test_overlapping_statements_preserve_distinct_equal_deposits(self):
        second = "\n".join([
            SAVINGS, "OpeningBalance 1,000.00", DEPOSIT, DEPOSIT,
            "Jan102025 Contribution 100 1,200.00", "Jan312025 Closing Balance 1,200.00",
        ])
        seen = {}
        first_rows, _ = app.reconcile(parse(savings())[0], seen)
        other_rows, check = app.reconcile(parse(second, "overlap.pdf")[0], seen)
        self.assertEqual(len(first_rows), 2)
        self.assertEqual(len(other_rows), 1)
        self.assertEqual(other_rows[0]["Total value ($)"], 1200)
        self.assertEqual(check["Duplicates skipped"], 2)
        self.assertEqual(check["Status"], "OK")
        another = "Your account number 987654321\n" + savings()
        rows, _ = app.reconcile(app.parse_pages([another], "other.pdf")[0], seen)
        self.assertEqual(len(rows), 2)

    def test_same_day_deposit_with_intervening_withdrawal_is_real(self):
        text = "\n".join([
            SAVINGS, "OpeningBalance 1,000.00", DEPOSIT, "Jan102025 Withdrawal -100 1,000",
            DEPOSIT, "Mar312025 ClosingBalance 1,100.00",
        ])
        rows, check = app.reconcile(parse(text)[0], {})
        self.assertEqual(len(rows), 3)
        self.assertEqual(check["Status"], "OK")

    def test_running_mismatch_even_when_closing_matches(self):
        position, = parse(savings().replace("1,100.00", "1,101.00"))
        _, check = app.reconcile(position, {})
        self.assertEqual(check["Status"], "MISMATCH")
        self.assertEqual(check["Difference"], 0)
        self.assertIn("2025-01-10", check["Details"])

    def test_savings_interest_is_reinvested_and_closing_difference_is_signed(self):
        text = savings().replace("Contribution", "Interest Reinvested").replace(
            "ClosingBalance 900.00", "ClosingBalance 910.00"
        )
        rows, check = app.reconcile(parse(text)[0], {})
        self.assertEqual(rows[0]["Trancfer Account"], "Income:Savings interest")
        self.assertEqual(check["Status"], "MISMATCH")
        self.assertEqual(check["Difference"], -10)

    def test_zero_opening_is_distinct_from_missing_balance(self):
        table = SAVINGS + "\nOpeningBalance 0.00\nJan102025 Contribution 100 100\n"
        closing = "Mar312025 ClosingBalance 100"
        for text, status in [(table, "INCOMPLETE"), (table + closing, "OK"),
                             (table.replace("OpeningBalance 0.00", "") + closing, "INCOMPLETE")]:
            _, report = app.reconcile(parse(text)[0], {})
            self.assertEqual(report["Status"], status)

    def test_capital_is_reported_once_without_creating_shares_or_cash(self):
        text = "\n".join([
            FUNDS, FUND, "Dec312024 ReturnofCapital 0.19", "(0.0187000)", OPEN,
            "Dec 31 2024 Income Record Date Holdings 10.000",
            "Mar312025 ClosingBalance 30.00 10.000 300.00",
        ])
        rows, report = app.reconcile(parse(text)[0], {})
        self.assertFalse(rows)
        self.assertEqual(report["Status"], "OK")
        self.assertIn("2024-12-31 Return of capital $0.19", report["Details"])
        with patch.object(app, "read_statement", side_effect=lambda p: parse(text, p.name)):
            batch = app.process_files(["one.pdf", "two.pdf"])
        self.assertFalse(batch.rows)
        self.assertEqual(batch.capital_returns, [
            {"Date": "2024-12-31", "Account": "Assets:Test:RBF1234",
             "Value": Decimal("0.19"), "Source PDF": "one.pdf"}])
        with self.assertRaises(ValueError):
            parse(text.replace("0.19", "unknown"))

    def test_second_fund_reinvestment_stays_in_its_fund(self):
        first = mutual().replace("RBF1234", "RBF460")
        second = "\n".join(["Index fund (RBF556)", "Opening Balance 30 41.662 1249.86",
                            "Dec192025 Income Record Date Holdings 41.662",
                            "Dec192025 Income Reinvested 29.66 26.6858 1.111 42.773 1141.43",
                            "Dec312025 Closing Balance 30 42.773 1283.19"])
        _, position = parse(first + "\n" + second)
        rows, report = app.reconcile(position, {})
        self.assertEqual(report["Status"], "OK")
        self.assertEqual(rows[0]["Account"], "Assets:Test:RBF556")
        self.assertEqual(rows[0]["Trancfer Account"], "Income:Test")

    def test_batch_export_only_publishes_after_all_files_pass(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            output = root / "out.csv"
            report = root / "out_reconciliation.csv"
            output.write_text("old export")
            files = [root / "good.pdf", root / "second.PDF"]
            fixtures = {"good.pdf": mutual()}

            def read(path):
                return parse(fixtures[path.name], path.name)

            def run(check_only=False):
                mode = ["--check"] if check_only else ["--output", str(output)]
                with patch.object(app, "read_statement", read), redirect_stdout(io.StringIO()), \
                     redirect_stderr(io.StringIO()):
                    return app.main([*mode, "--report", str(report), *map(str, files)])

            for text, status in [("", "ERROR"), (savings().replace("900.00", "901.00"), "MISMATCH"),
                                 (mutual().replace(CLOSE, ""), "INCOMPLETE")]:
                fixtures["second.PDF"] = text
                self.assertNotEqual(run(), 0)
                self.assertEqual(output.read_text(), "old export")
                with report.open() as f:
                    self.assertEqual([r["Status"] for r in csv.DictReader(f)], ["OK", status])
            fixtures["second.PDF"] = mutual()
            self.assertEqual(run(check_only=True), 0)
            self.assertEqual(output.read_text(), "old export")
            self.assertEqual(run(), 0)
            with output.open() as f:
                reader = csv.DictReader(f)
                self.assertEqual(reader.fieldnames, app.COLUMNS)
                rows = list(reader)
                self.assertEqual(len(rows), 1)
                self.assertIn("src = good.pdf", rows[0]["Description"])
            with report.open() as f:
                self.assertEqual([r["Duplicates skipped"] for r in csv.DictReader(f)], ["0", "1"])

    def test_failed_file_cannot_hide_a_valid_trade_or_leak_partial_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            bad = root / "a.pdf"
            good = root / "b.pdf"
            unreadable = root / "c.pdf"
            output = root / "my export.csv"
            bad_table = mutual() + "\n" + savings().replace("ClosingBalance 900", "ClosingBalance 999")

            def read(path):
                if path == unreadable:
                    raise OSError("Unreadable PDF")
                return parse(bad_table if path == bad else mutual(), path.name)

            progress = []
            with patch.object(app, "read_statement", read):
                batch = app.process_files([good, bad, good, unreadable],
                                          lambda i, n, p: progress.append((i, n, p)))
            self.assertEqual(progress, [(1, 3, bad), (2, 3, good), (3, 3, unreadable)])
            self.assertEqual(set(batch.errors), {bad, unreadable})
            self.assertEqual(batch.errors[unreadable], "Unreadable PDF")
            self.assertEqual(len(batch.rows), 1)
            self.assertIn("src = b.pdf", batch.rows[0]["Description"])
            self.assertEqual(batch.duplicates, 0)
            self.assertFalse(list(root.iterdir()))
            with self.assertRaises(ValueError):
                batch.save(output)
            batch.save(output, allow_partial=True)
            with output.open() as file:
                self.assertEqual(len(list(csv.DictReader(file))), 1)
            with self.assertRaises(ValueError):
                batch.save(bad, allow_partial=True)

    def test_same_filename_in_two_directories_is_not_a_duplicate_path(self):
        first = Path("/one/bank.pdf")
        second = Path("/two/bank.pdf")
        with patch.object(app, "read_statement", side_effect=[parse(mutual()), parse(savings())]):
            batch = app.process_files([first, second])
        self.assertEqual(batch.files, [first, second])
        self.assertEqual(len(batch.rows), 3)

    def test_empty_and_failed_batches_cannot_be_downloaded(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for files in ([], [root / "missing.pdf"]):
                batch = app.process_files(files)
                with self.assertRaises(ValueError):
                    batch.save(root / "out.csv", allow_partial=True)
                self.assertFalse(list(root.iterdir()))


if __name__ == "__main__":
    unittest.main()
