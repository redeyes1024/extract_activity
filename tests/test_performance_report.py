"""Visual reports must match the selected portfolio, close and review status."""

import tempfile
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

import pdfplumber

from src import extract_rbc_activity as app, performance as perf, performance_report as report


class VisualReports(unittest.TestCase):
    def setUp(self):
        files = tempfile.TemporaryDirectory()
        self.addCleanup(files.cleanup)
        self.root = Path(files.name)
        self.source = self.root / "private-statement.pdf"
        self.source.write_bytes(b"preserve")
        start = date(2023, 12, 31)
        self.end = date(2024, 12, 31)
        events = (perf.Event(date(2024, 5, 6), "Personal", D(50), "Purchase <A> & B"),
                  perf.Event(date(2024, 6, 6), "Federal", D(10), "Grant - 01"),
                  perf.Event(date(2024, 8, 1), "Reinvested", D(10), "Reinvested income"))
        a = perf.Period(start, self.end, D(100), D(185), events, self.source.name)
        b = perf.Period(self.end, date(2025, 12, 31), D(185), D(242), (), "later.pdf")
        self.portfolio = perf.Portfolio("Assets:Investments:Family & <Plan>", [a, b])
        self.batch = app.Batch([self.source], performance="rbc")
        perf.register(self.batch, self.portfolio)
        perf.register(self.batch, perf.Portfolio("Unselected account", [a]))

    def export(self, ext):
        path = self.root / ("output." + ext)
        self.batch.save(path, report=True, portfolio=self.portfolio, as_of=self.end)
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        return path

    def test_html_is_offline_escaped_and_scoped(self):
        html = self.export("html").read_text()
        self.assertEqual(html.count("data:image/svg+xml;base64,"), 2)
        for value in ("Family &amp; &lt;Plan&gt;", "Purchase &lt;A&gt; &amp; B", "$185.00",
                      "2024-12-31", "XIRR with grants as benefit", "25.00", "Federal",
                      "Growth composition", "Other growth", "40.00%", "60.00%", "width:40.00%"):
            self.assertIn(value, html)
        for value in ("2025-12-31", "Unselected account", "private-statement", "<script", "http://", "https://"):
            self.assertNotIn(value, html)

    def test_pdf_is_searchable_and_scoped(self):
        with pdfplumber.open(self.export("PDF")) as pdf:
            text = "\n".join(p.extract_text() for p in pdf.pages)
            self.assertTrue(all(p.width == 612 and p.height == 792 for p in pdf.pages))
        for value in ("$185.00", "2024-12-31", "Family & <Plan>", "Grant - 01", "Portfolio value",
                      "Rolling one-year returns", "Breakdown", "Review", "Statements", "Activity",
                      "Growth composition", "Other growth", "40.00%", "60.00%"):
            self.assertIn(value, text)
        for value in ("2025-12-31", "Unselected account", "private-statement"):
            self.assertNotIn(value, text)

    def test_long_activity_repeats_headers_and_preserves_all_rows(self):
        p = self.portfolio.periods[0]
        events = tuple(perf.Event(p.end, "Reinvested", D(1), f"Fill {n:03}") for n in range(110))
        pf = perf.Portfolio("Long history", [perf.Period(p.start, p.end, D(100), D(210), events, "a.pdf")])
        batch = app.Batch([], performance="rbc")
        perf.register(batch, pf)
        path = self.root / "many.pdf"
        batch.save(path, report=True)
        with pdfplumber.open(path) as pdf:
            text = [p.extract_text() for p in pdf.pages]
        self.assertGreaterEqual(len(text), 4)
        self.assertTrue(all("XIRR cash flow" in page for page in text if "Fill " in page))
        self.assertEqual(sum(page.count("Fill ") for page in text), len(events))
        self.assertIn("Fill 109", text[-1])

    def test_missing_dates_show_review_and_no_fabricated_rate(self):
        p = perf.Period(date(2023, 12, 31), self.end, D(100), D(145), (), "plan.pdf",
                        plan_totals=(D(30), D(10)), missing_dates=True)
        pf = perf.Portfolio("Plan", [p])
        batch = app.Batch([], performance="sun")
        perf.register(batch, pf)
        path = self.root / "plan.html"
        batch.save(path, report=True)
        text = path.read_text()
        self.assertIn("Need website dates", text)
        self.assertIn("No complete year", text)
        self.assertIn("Employer", text)
        self.assertIn("No dated activity", text)
        self.assertIn("Total only", text)
        self.assertNotIn('class="mix"', text)
        self.assertEqual(text.count("data:image/svg+xml;base64,"), 1)

    def test_incomplete_and_negative_composition_never_show_manufactured_percentages(self):
        chart = report.Composition([
            {"Period": "1 year", "Growth": D(-7), "Reinvested": D(3), "Other growth": D(-10)},
            {"Period": "3 years", "Growth": D(0), "Reinvested": D(5), "Other growth": D(-5)},
            {"Period": "5 years", "Growth": D(5), "Reinvested": D(8), "Other growth": D(-3)},
            {"Period": "Since start", "Growth": D(70), "Reinvested": D(2)},
        ], False)
        self.assertEqual([row[1] for row in chart.rows],
                         ["Net loss", "No net growth", "Offsetting loss", "Incomplete activity"])
        self.assertEqual(chart.rows[-1][2], ("—", "—", "70.00"))
        self.assertIn("-10.00", chart.describe())
        self.assertNotIn("%", chart.describe())

    def test_reject_ambiguous_or_unsafe_save_and_preserve_existing_files(self):
        target = self.root / "report.pdf"
        target.write_bytes(b"old report")
        for path, options in [(target, {}), (target, {"report": True}),
                              (self.source, {"report": True, "portfolio": self.portfolio}),
                              (target, {"report": True, "portfolio": self.portfolio, "as_of": date(2025, 1, 1)}),
                              (target, {"report": True, "prices": True})]:
            with self.assertRaises(ValueError):
                self.batch.save(path, **options)
        with patch("src.performance_pdf.write_pdf", side_effect=OSError("Disk full")), self.assertRaises(OSError):
            self.batch.save(target, report=True, portfolio=self.portfolio)
        self.assertEqual(self.source.read_bytes(), b"preserve")
        self.assertEqual(target.read_bytes(), b"old report")
        self.assertEqual(set(self.root.iterdir()), {self.source, target})
        self.assertRaises(ValueError, app.Batch([]).save, target, report=True)
