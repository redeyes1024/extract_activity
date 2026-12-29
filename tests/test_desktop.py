"""Exercise GTK widgets in an offscreen window when a display is available."""

import csv
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src import desktop as ui
from src import extract_rbc_activity as app
from tests.test_direct_investing import activity, BUY, CON, DIST, REI, MAPPINGS
from tests.test_extract_rbc_activity import FUND, mutual, parse
from tests.test_sun_life import SETTINGS, WEB
from tests.test_sun_statements import statement


class IconTests(unittest.TestCase):
    def test_icon_scales_for_menu_header_and_task_switcher(self):
        for size in (16, 36, 64, 256):
            icon = ui.app_icon(size)
            self.assertEqual((icon.get_width(), icon.get_height()), (size, size))
            self.assertTrue(icon.get_has_alpha())


@unittest.skipUnless(ui.Gtk.init_check([])[0], "GTK display unavailable")
class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ui.apply_style()

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.small = self.root / "Zulu & Smith.PDF"
        self.large = self.root / "alpha.pdf"
        self.large.write_bytes(b"0" * 20000)
        self.small.write_bytes(b"0" * 75)
        self.window = ui.Gtk.OffscreenWindow()
        self.window.set_size_request(960, 620)
        self.addCleanup(self.window.destroy)
        self.config = self.root / "settings" / "config.ini"
        self.panel = ui.Extractor(app.process_files, lambda: app.Settings(self.config, self.applied))
        self.saved_config = None
        self.window.add(self.panel)
        self.window.show()

    def applied(self, config):
        self.saved_config = config

    def test_select_more_sort_remove_and_keep_original_files(self):
        panel = self.panel
        self.assertEqual(len(panel.files), 0)
        self.assertFalse(panel.process_button.get_sensitive())
        with patch.object(ui.Gtk, "FileChooserDialog") as chooser:
            chooser.return_value.run.return_value = ui.Gtk.ResponseType.OK
            chooser.return_value.get_filenames.return_value = [str(self.small)]
            panel.add_button.clicked()
            chooser.return_value.set_select_multiple.assert_called_once_with(True)
        panel.add_files([self.large, self.small])
        self.assertEqual([row[0] for row in panel.files], [self.large.name, self.small.name])
        panel.view.get_column(1).clicked()
        self.assertEqual([row[1] for row in panel.files], [75, 20000])
        panel.view.get_column(1).clicked()
        self.assertEqual([row[1] for row in panel.files], [20000, 75])
        panel.view.get_column(0).clicked()
        panel.view.get_column(0).clicked()
        self.assertEqual(panel.files[0][0], self.small.name)
        panel.view.get_selection().select_path(0)
        panel.remove_button.clicked()
        self.assertEqual([row[0] for row in panel.files], [self.large.name])
        panel.view.get_selection().select_all()
        panel.remove_selected()
        self.assertTrue(panel.empty.get_visible())
        self.assertFalse(panel.process_button.get_sensitive())
        self.assertTrue(self.large.exists() and self.small.exists())

    def process(self, *paths):
        self.panel.add_files(paths)
        self.panel.process_button.clicked()
        self.assertTrue(self.panel.busy)
        deadline = time.monotonic() + 5
        while self.panel.busy and time.monotonic() < deadline:
            ui.GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        self.assertEqual(self.panel.pages.get_visible_child_name(), "results")

    def test_review_partial_batch_cancel_then_save_and_go_back(self):
        def read(path):
            if path == self.small:
                raise ValueError("Damaged PDF")
            return parse(mutual(), path.name)

        with patch.dict(app.ACCOUNT_MAP, {"123456789": "Assets:Test"}), \
             patch.object(app, "read_statement", read):
            self.process(self.small, self.large)
        panel = self.panel
        self.assertEqual(panel.batch.errors, {self.small: "Damaged PDF"})
        self.assertEqual(len(panel.batch.rows), 1)
        self.assertTrue(panel.download.get_sensitive())
        self.assertEqual(panel.format_picker.get_active_id(), "multi")
        panel.format_picker.set_active_id("single")
        with patch.object(panel, "message", return_value=False) as warning, \
             patch.object(ui.Gtk, "FileChooserDialog") as chooser:
            panel.download.clicked()
            warning.assert_called_once()
            chooser.assert_not_called()
        with patch.object(panel, "message", return_value=True), \
             patch.object(ui.Gtk, "FileChooserDialog") as chooser:
            chooser.return_value.run.return_value = ui.Gtk.ResponseType.OK
            chooser.return_value.get_filename.return_value = str(self.root / "export")
            panel.download.clicked()
        with (self.root / "export.csv").open() as f:
            reader = csv.DictReader(f)
            self.assertEqual(reader.fieldnames, app.COLUMNS)
            self.assertEqual(len(list(reader)), 1)
        panel.go_back()
        self.assertEqual(panel.pages.get_visible_child_name(), "files")
        self.assertEqual(len(panel.files), 2)
        self.assertIsNone(panel.batch)
        self.assertIsNone(panel.pages.get_child_by_name("results"))

    def test_performance_dashboard_switches_portfolio_and_saves_only_a_report(self):
        from tests.test_performance import example, pdf
        panel = self.panel
        panel.rbc_task.set_active_id("rbc-performance")
        self.assertFalse(panel.add_csv.get_visible())
        docs = {self.large: example(), self.small: example().replace("123456789", "987654321")}
        accounts = {"123456789": "Assets:Example RRSP", "987654321": "Assets:Example TFSA"}
        with patch.object(app, "ACCOUNT_MAP", accounts), \
             patch.object(app.perf.pdfplumber, "open", side_effect=lambda p: pdf(docs[p])):
            self.process(self.large, self.small)
        dashboard = panel.performance_view
        self.assertEqual(dashboard.asof.get_active_text(), "2025-12-31")
        self.assertEqual(dashboard.portfolio.name, "Assets:Example RRSP")
        dashboard.pick.set_active(1)
        self.assertEqual(dashboard.portfolio.name, "Assets:Example TFSA")
        self.assertEqual(dashboard.tabs.get_n_pages(), 7)
        self.assertEqual(dashboard.tabs.get_tab_label_text(dashboard.tabs.get_nth_page(3)), "Growth composition")
        with patch.object(ui.Gtk, "FileChooserDialog") as chooser:
            chooser.return_value.run.return_value = ui.Gtk.ResponseType.OK
            chooser.return_value.get_filename.return_value = str(self.root / "report.csv")
            panel.download.clicked()
        with (self.root / "report.csv").open() as saved:
            self.assertEqual(next(csv.reader(saved)), app.perf.REPORT_COLUMNS)
        panel.go_back()
        self.assertIsNone(panel.performance_view)

    def test_visual_buttons_use_current_selection_and_add_extension(self):
        from datetime import date
        from decimal import Decimal
        from src import performance as perf
        panel = self.panel
        panel.rbc_task.set_active_id("rbc-performance")
        batch = app.Batch([], performance="rbc")
        periods = [perf.Period(date(year-1, 12, 31), date(year, 12, 31),
                               Decimal(100 + i), Decimal(101 + i), (), "statement.pdf")
                   for i, year in enumerate((2024, 2025))]
        for name in ("Unselected portfolio", "Selected"):
            perf.register(batch, perf.Portfolio(name, periods))
        panel.finish(batch)
        panel.performance_view.pick.set_active(1)
        panel.performance_view.asof.set_active(1)
        for ext, save in (("html", panel.save_html), ("pdf", panel.save_pdf)):
            with patch.object(ui.Gtk, "FileChooserDialog") as chooser:
                chooser.return_value.run.side_effect = [ui.Gtk.ResponseType.OK, ui.Gtk.ResponseType.CANCEL]
                chooser.return_value.get_filename.return_value = str(self.root / "portfolio")
                save.clicked()
                name = chooser.return_value.set_current_name.call_args.args[0]
                self.assertIn("Selected-2024-12-31." + ext, name)
            self.assertTrue((self.root / ("portfolio." + ext)).is_file())
        html = (self.root / "portfolio.html").read_text()
        self.assertIn("Selected", html)
        self.assertNotIn("Unselected portfolio", html)
        self.assertNotIn("2025-12-31", html)
        panel.go_back()
        panel.finish(app.Batch([], performance="rbc"))
        self.assertFalse(panel.save_pdf.get_sensitive() or panel.save_html.get_sensitive())

    def test_sun_performance_accepts_optional_web_history(self):
        panel = self.panel
        panel.source.set_active_id("sun")
        panel.sun_task.set_active_id("sun-performance")
        self.assertTrue(panel.sun_task.get_visible())
        self.assertFalse(panel.rbc_task.get_visible())
        activity_file = self.root / "activity.csv"
        activity_file.write_text(WEB)
        panel.add_files([activity_file])
        self.assertFalse(panel.process_button.get_sensitive())
        with patch.object(app, "SUN_SETTINGS", SETTINGS), \
             patch.object(app.sun_statements, "read_pdf", return_value=statement()):
            self.process(self.small)
        self.assertEqual(panel.batch.performance, "sun")
        self.assertFalse(panel.batch.rows)
        self.assertTrue(panel.download.get_sensitive())
        self.assertEqual(panel.performance_view.asof.get_active_text(), "2026-03-31")

    def test_mortgage_workflow_requires_pdf_date_and_confirmed_allocations(self):
        from tests.test_mortgage import ACCOUNTS, CSV, FIRST, SECOND
        panel = self.panel
        panel.rbc_task.set_active_id("mortgage")
        panel.multi_split = False
        csv_path = self.root / "checking.csv"
        csv_path.write_text(CSV)
        panel.add_files([csv_path])
        self.assertFalse(panel.process_button.get_sensitive())
        self.assertTrue(panel.mortgage_range.get_visible())
        self.assertTrue(panel.add_button.get_sensitive())
        self.assertFalse(panel.rbc_task.get_sensitive())
        panel.add_files([self.small])
        self.assertFalse(panel.process_button.get_sensitive())
        panel.mortgage_start.set_text("2025-01-03")
        panel.provisional.set_active(True)
        with patch.object(app.loan, "read_pdf", side_effect={self.small: FIRST, self.large: SECOND}.__getitem__), \
             patch.object(app, "MORTGAGE_SETTINGS", ACCOUNTS):
            self.process(self.large)
        self.assertTrue(panel.batch.mortgage)
        self.assertFalse(panel.provisional.get_active())
        self.assertEqual(len(panel.batch.rows), 2)
        self.assertTrue(panel.download.get_sensitive())
        with patch.object(panel, "message", return_value=False), \
             patch.object(ui.Gtk, "FileChooserDialog") as chooser:
            panel.download.clicked()
            chooser.assert_not_called()
        with patch.object(panel, "message", return_value=True), \
             patch.object(ui.Gtk, "FileChooserDialog") as chooser:
            chooser.return_value.run.return_value = ui.Gtk.ResponseType.OK
            chooser.return_value.get_filename.return_value = str(self.root / "allocations.csv")
            panel.download.clicked()
        with (self.root / "allocations.csv").open() as f:
            self.assertEqual(next(csv.reader(f)), app.SPLIT_COLUMNS)
        panel.go_back()
        panel.open_settings()
        editor = panel.pages.get_child_by_name("settings")
        self.assertEqual(set(editor.mortgage), set(ACCOUNTS))

    def test_all_failed_disables_download_and_back_allows_retry(self):
        with patch.object(app, "read_statement", side_effect=ValueError("Missing account")):
            self.process(self.large)
        self.assertFalse(self.panel.download.get_sensitive())
        self.panel.go_back()
        self.assertTrue(self.panel.process_button.get_sensitive())
        self.assertEqual(len(list(self.root.iterdir())), 2)

    def test_capital_disclosure_has_its_own_review_tab(self):
        text = mutual().replace(FUND, FUND + "\nDec312024 ReturnofCapital 1.25")
        with patch.dict(app.ACCOUNT_MAP, {"123456789": "Assets:Test"}), \
             patch.object(app, "read_statement", return_value=parse(text)):
            self.process(self.large)
        self.assertEqual(len(self.panel.batch.rows), 1)
        page = self.panel.pages.get_child_by_name("results")
        tabs = next(w for w in page.get_children() if isinstance(w, ui.Gtk.Box)
                    and any(isinstance(t, ui.Gtk.Notebook) for t in w.get_children()))
        notebook = next(t for t in tabs.get_children() if isinstance(t, ui.Gtk.Notebook))
        self.assertEqual(notebook.get_tab_label_text(notebook.get_nth_page(0)), "GnuCash splits (2)")
        self.assertEqual(notebook.get_tab_label_text(notebook.get_nth_page(-1)), "Return of capital (1)")
        self.panel.format_picker.set_active_id("single")
        self.assertFalse(notebook.get_nth_page(0).get_visible())
        self.panel.format_picker.set_active_id("multi")
        self.assertTrue(notebook.get_nth_page(0).get_visible())

    def test_drop_files_and_save_separate_report(self):
        data = Mock()
        data.get_uris.return_value = [self.small.as_uri(), self.large.as_uri()]
        self.panel.drop_files(None, None, 0, 0, data, 0, 0)
        self.assertEqual({row[2] for row in self.panel.files}, {str(self.small), str(self.large)})
        with patch.dict(app.ACCOUNT_MAP, {"123456789": "Assets:Test"}), \
             patch.object(app, "read_statement", side_effect=lambda path: parse(mutual(), path.name)):
            self.process()
        self.assertEqual(self.panel.batch.duplicates, 1)
        self.assertTrue(self.panel.download.get_sensitive())
        self.assertEqual(len(list(self.root.iterdir())), 2)
        report = self.root / "balances.csv"
        with patch.object(ui.Gtk, "FileChooserDialog") as chooser:
            chooser.return_value.run.return_value = ui.Gtk.ResponseType.OK
            chooser.return_value.get_filename.return_value = str(report)
            self.panel.save(report=True)
        with report.open() as stream:
            reader = csv.DictReader(stream)
            self.assertEqual(reader.fieldnames, app.REPORT_COLUMNS)
            self.assertEqual([row["Status"] for row in reader], ["OK", "OK"])

    def open_settings(self):
        self.panel.settings_button.clicked()
        self.assertEqual(self.panel.pages.get_visible_child_name(), "settings")
        return self.panel.pages.get_child_by_name("settings")

    def test_direct_investing_selection_preview_and_confirmation(self):
        source = activity(self.root / "broker.CSV", [CON, BUY, DIST, REI])
        with patch.object(ui.Gtk, "FileChooserDialog") as chooser:
            chooser.return_value.run.return_value = ui.Gtk.ResponseType.OK
            chooser.return_value.get_filenames.return_value = [str(source)]
            self.panel.add_csv.clicked()
        self.assertFalse(self.panel.add_button.get_sensitive())
        with patch.object(self.panel, "message") as alert:
            self.panel.add_files([self.small])
            alert.assert_called_once()
        with patch.multiple(app, CONFIG_ERROR="", DIRECT_ROWS=MAPPINGS, CASH_SUFFIX="Cash"):
            self.process()
        self.assertEqual(len(self.panel.batch.rows), 3)
        self.assertEqual(len(self.panel.batch.contributions), 1)
        with patch.object(self.panel, "message", return_value=False), \
             patch.object(ui.Gtk, "FileChooserDialog") as chooser:
            self.panel.download.clicked()
            chooser.assert_not_called()
        export = self.root / "export.csv"
        with patch.object(self.panel, "message", return_value=True), \
             patch.object(ui.Gtk, "FileChooserDialog") as chooser:
            chooser.return_value.run.return_value = ui.Gtk.ResponseType.OK
            chooser.return_value.get_filename.return_value = str(export)
            self.panel.download.clicked()
        with export.open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 5)
        self.assertEqual(len({row["Transaction ID"] for row in rows}), 2)
        self.assertEqual([row["Value"] for row in rows[-3:]], ["20.55", "2.19", "-22.74"])
        chooser.return_value.set_current_name.assert_called_once_with("rbc_direct_investing_multi.csv")
        self.panel.go_back()
        self.panel.view.get_selection().select_all()
        self.panel.remove_selected()
        self.assertTrue(self.panel.add_button.get_sensitive())

    def test_statement_review_combines_sources_and_saves_only_prices(self):
        panel = self.panel
        panel.source.set_active_id("sun")
        panel.sun_task.set_active_id("statements")
        source = self.root / "web.csv"
        source.write_text(WEB)
        panel.add_files([source])
        self.assertTrue(panel.add_button.get_sensitive())
        self.assertFalse(panel.range_box.get_visible())
        self.assertFalse(panel.process_button.get_sensitive())
        self.assertIn("Add a plan PDF", panel.summary.get_text())
        inputs = {self.small: statement()}
        with patch.multiple(app, SUN_SETTINGS=SETTINGS, CONFIG_ERROR=""), \
             patch.object(app.sun_statements, "read_pdf", side_effect=lambda path, fund: inputs[path]):
            self.process(self.small)
        self.assertEqual(panel.batch.sun_life, "statements")
        self.assertFalse(panel.batch.rows)
        self.assertFalse(panel.sun_task.get_sensitive())
        self.assertEqual(panel.batch.checks[0]["Activity"], "Match")
        self.assertEqual(panel.download.get_accessible().get_name(), "Save prices")
        export = self.root / "prices.csv"
        with patch.object(ui.Gtk, "FileChooserDialog") as chooser:
            chooser.return_value.run.return_value = ui.Gtk.ResponseType.OK
            chooser.return_value.get_filename.return_value = str(export)
            panel.download.clicked()
            chooser.return_value.set_current_name.assert_called_once_with("sun_life_prices.csv")
        self.assertEqual(export.read_text(), "Date,Amount\n2026-03-31,24.0000\n")
        panel.go_back()
        self.assertFalse(panel.source.get_sensitive())
        source.write_text("broken")
        with patch.multiple(app, SUN_SETTINGS=SETTINGS, CONFIG_ERROR=""), \
             patch.object(app.sun_statements, "read_pdf", side_effect=lambda path, fund: inputs[path]):
            self.process()
        self.assertFalse(panel.download.get_sensitive())
        self.assertIn(source, panel.batch.errors)

    def test_two_sources_and_switching_sun_life_tasks(self):
        panel = self.panel
        self.assertEqual([row[0] for row in panel.source.get_model()], ["RBC", "Sun Life"])
        self.assertEqual(panel.mode, "rbc")
        self.assertFalse(panel.sun_task.get_visible())
        panel.source.set_active_id("sun")
        self.assertTrue(panel.sun_task.get_visible())
        self.assertEqual([row[0] for row in panel.sun_task.get_model()],
                         ["Website activity", "Statement reconciliation", "Performance"])
        self.assertEqual(panel.mode, "website")
        self.assertFalse(panel.add_button.get_visible())
        activity_file = self.root / "activity.csv"
        activity_file.write_text(WEB)
        panel.add_files([activity_file])
        self.assertFalse(panel.source.get_sensitive())
        self.assertTrue(panel.range_box.get_visible())
        panel.from_date.set_text("2026-01-01")
        panel.include_unpaired.set_active(True)
        panel.sun_task.set_active_id("statements")
        self.assertTrue(panel.add_button.get_visible())
        self.assertFalse(panel.range_box.get_visible())
        self.assertFalse(panel.process_button.get_sensitive())
        panel.sun_task.set_active_id("website")
        self.assertTrue(panel.process_button.get_sensitive())
        self.assertFalse(panel.include_unpaired.get_active())
        self.assertEqual(panel.from_date.get_text(), "2026-01-01")
        panel.view.get_selection().select_all()
        panel.remove_selected()
        self.assertTrue(panel.source.get_sensitive())
        self.assertEqual(panel.from_date.get_text(), "")
        panel.sun_task.set_active_id("statements")
        panel.source.set_active_id("rbc")
        self.assertFalse(panel.sun_task.get_visible())
        self.assertTrue(panel.add_button.get_visible())
        panel.source.set_active_id("sun")
        self.assertEqual(panel.mode, "website")

    def test_website_preview_keeps_deposit_and_buy_together_and_offers_prices(self):
        panel = self.panel
        panel.source.set_active_id("sun")
        self.assertFalse(panel.add_button.get_sensitive())
        with patch.object(panel, "message") as message:
            panel.add_files([self.small])
            message.assert_called_once()
            self.assertFalse(len(panel.files))
        source = self.root / "activity.csv"
        source.write_text(WEB)
        panel.add_files([source])
        self.assertTrue(panel.include_unpaired.get_visible())
        panel.include_unpaired.set_active(True)
        panel.from_date.set_text("2025-01-01")
        self.assertFalse(panel.include_unpaired.get_active())
        with patch.multiple(app, SUN_SETTINGS=SETTINGS, CONFIG_ERROR=""):
            self.process()
        self.assertEqual(panel.batch.sun_life, "website")
        self.assertEqual(len(panel.batch.rows), 4)
        self.assertTrue(panel.save_prices.get_sensitive())
        with patch.object(panel, "message", return_value=False) as warning, \
             patch.object(ui.Gtk, "FileChooserDialog") as chooser:
            panel.download.clicked()
            warning.assert_called_once()
            chooser.assert_not_called()
            prices = self.root / "prices.csv"
            chooser.return_value.run.return_value = ui.Gtk.ResponseType.OK
            chooser.return_value.get_filename.return_value = str(prices)
            panel.save_prices.clicked()
            self.assertEqual(prices.read_text(), "Date,Amount\n2026-03-12,25.0000\n")
            warning.assert_called_once()
            warning.return_value = True
            export = self.root / "out.csv"
            chooser.return_value.get_filename.return_value = str(export)
            panel.download.clicked()
            with export.open() as stream:
                self.assertEqual([r["Action"] for r in csv.DictReader(stream)],
                                 ["Deposit", "", "Buy", ""] * 2)

    def test_sun_life_settings_keep_the_website_accounts(self):
        editor = self.open_settings()
        for key, field in editor.sun_life.items():
            field.set_text(SETTINGS[key])
        editor.sun_life["cash_account"].set_text(SETTINGS["member_income_account"])
        editor.save_button.clicked()
        self.assertEqual(editor.tabs.get_current_page(), 6)
        editor.sun_life["cash_account"].set_text(SETTINGS["cash_account"])
        editor.save_button.clicked()
        self.assertEqual(dict(self.saved_config["sun_life"]), SETTINGS)

    def test_direct_investing_settings(self):
        editor = self.open_settings()
        editor.broker_accounts.add_button.clicked()
        number, parent, income = editor.broker_accounts.rows[0]
        self.assertFalse(number.get_visibility())
        for field, value in zip((number, parent, income), MAPPINGS[0][0]):
            field.set_text(value)
        editor.etfs.add_button.clicked()
        symbol, path = editor.etfs.rows[-1]
        symbol.set_text("ABC")
        editor.save_button.clicked()
        self.assertEqual(editor.tabs.get_current_page(), 5)
        path.set_text("ETFs:ABC")
        editor.save_button.clicked()
        editor = self.open_settings()
        self.assertEqual(editor.broker_accounts.values(), MAPPINGS[0])
        self.assertIn(("ABC", "ETFs:ABC"), editor.etfs.values())

    def test_settings_controls_save_and_reload(self):
        panel = self.panel
        panel.add_files([self.small])
        editor = self.open_settings()
        editor.accounts.add_button.clicked()
        number, parent = editor.accounts.rows[0]
        self.assertFalse(number.get_visibility())
        editor.accounts.show_numbers.set_active(True)
        self.assertTrue(number.get_visibility())
        number.set_text("123456789")
        parent.set_text("Assets:TFSA")
        editor.accounts.add_button.clicked()
        editor.accounts.grid.get_child_at(2, 2).clicked()
        self.assertEqual(len(editor.accounts.rows), 1)
        editor.actions.add_button.clicked()
        name, choice = editor.actions.rows[-1]
        name.set_text("New activity")
        choice.set_active(1)
        editor.reinvest.set_text("Income:Dividends:New")
        editor.interest.set_text("Income:Bank interest")
        editor.cash_suffix.set_text("Available")
        editor.fund_grants.set_active(False)
        self.assertFalse(editor.grant_account.get_sensitive())
        editor.save_button.clicked()
        self.assertEqual(panel.pages.get_visible_child_name(), "files")
        self.assertIsNotNone(self.saved_config)
        self.assertEqual(len(panel.files), 1)
        self.assertEqual(self.saved_config["actions"]["New activity"], "Reinvest")
        editor = self.open_settings()
        self.assertFalse(editor.accounts.show_numbers.get_active())
        self.assertEqual(editor.accounts.values(), [("123456789", "Assets:TFSA")])
        self.assertEqual(editor.reinvest.get_text(), "Income:Dividends:New")
        self.assertEqual(editor.interest.get_text(), "Income:Bank interest")
        self.assertFalse(editor.fund_grants.get_active())
        self.assertEqual(editor.cash_suffix.get_text(), "Available")
        editor.cash_suffix.set_text("Discard")
        editor.cancel.clicked()
        self.assertEqual(app.load_config(self.config)["transfer_accounts"]["cash_suffix"], "Available")

    def test_settings_invalid_form_and_cancel_preserve_results(self):
        with patch.object(app, "read_statement", side_effect=ValueError("Unknown account")):
            self.process(self.large)
        previous = self.panel.batch
        editor = self.open_settings()
        editor.accounts.add_button.clicked()
        editor.tabs.set_current_page(2)
        editor.save_button.clicked()
        self.assertEqual(editor.tabs.get_current_page(), 0)
        self.assertEqual(self.panel.pages.get_visible_child_name(), "settings")
        self.assertIn("6 to 12", editor.status.get_text())
        self.assertFalse(self.config.exists())
        editor.cancel.clicked()
        self.assertEqual(self.panel.pages.get_visible_child_name(), "results")
        self.assertIs(self.panel.batch, previous)
        editor = self.open_settings()
        editor.accounts.add_button.clicked()
        number, path = editor.accounts.rows[0]
        number.set_text("123456789")
        path.set_text("Assets:TFSA")
        editor.save_button.clicked()
        self.assertEqual(self.panel.pages.get_visible_child_name(), "files")
        self.assertIsNone(self.panel.batch)
        self.assertEqual(len(self.panel.files), 1)
        self.assertTrue(self.panel.process_button.get_sensitive())

    def test_grant_overrides_validate_and_reopen(self):
        editor = self.open_settings()
        editor.accounts.add_button.clicked()
        number, parent = editor.accounts.rows[0]
        number.set_text("123456789")
        parent.set_text("Assets:RESP")
        editor.fund_grants.set_active(False)
        self.assertTrue(all(not entry.get_sensitive() for entry in editor.grant_accounts.values()))
        editor.fund_grants.set_active(True)
        editor.grant_accounts["PGQC - 02"].set_text("Assets:RESP:Cash")
        editor.save_button.clicked()
        self.assertEqual(editor.tabs.get_current_page(), 3)
        self.assertIn("must differ", editor.status.get_text())
        self.assertFalse(self.config.exists())
        editor.grant_accounts["PGQC - 02"].set_text("Income:Quebec:B")
        editor.grant_accounts["Grant - 01"].set_text("Income:Federal:A")
        editor.save_button.clicked()
        self.assertEqual(self.panel.pages.get_visible_child_name(), "files")
        editor = self.open_settings()
        self.assertEqual(editor.grant_accounts["PGQC - 02"].get_text(), "Income:Quebec:B")
        self.assertEqual(editor.grant_accounts["Grant - 01"].get_text(), "Income:Federal:A")
        self.assertEqual(editor.grant_accounts["Grant - 02"].get_text(), "")

    def make_backup(self):
        path = self.root / "backup.ini"
        draft = app.Settings(path, Mock())
        draft.accounts = [("123456789", "Assets:Saved")]
        draft.fund_grants = False
        draft.cash_suffix = "Available"
        draft.save()
        return path

    def test_backup_picker_extension_saved_copy_and_overwrite_prompt(self):
        self.config.parent.mkdir()
        self.config.write_bytes(self.make_backup().read_bytes())
        editor = self.open_settings()
        self.assertTrue(editor.backup_button.get_sensitive())
        editor.cash_suffix.set_text("Unsaved")
        dest = self.root / "copy.ini"
        with patch.object(ui.Gtk, "FileChooserDialog") as chooser, \
             patch.object(editor, "message", return_value=False) as confirm:
            dialog = chooser.return_value
            dialog.run.return_value = ui.Gtk.ResponseType.OK
            dialog.get_filename.return_value = str(dest.with_suffix(""))
            editor.backup_button.clicked()
            self.assertEqual(chooser.call_args.kwargs["action"], ui.Gtk.FileChooserAction.SAVE)
            self.assertTrue(dialog.set_current_name.call_args.args[0].endswith(".ini"))
            self.assertEqual(dest.read_bytes(), self.config.read_bytes())
            dest.write_text("keep")
            editor.backup_button.clicked()
            confirm.assert_called_once()
            self.assertEqual(dest.read_text(), "keep")
            confirm.return_value = True
            editor.backup_button.clicked()
            self.assertEqual(dest.read_bytes(), self.config.read_bytes())
            self.assertEqual(editor.cash_suffix.get_text(), "Unsaved")
            self.assertIsNone(self.saved_config)

    def test_restore_picker_review_cancel_and_confirm_unsaved_changes(self):
        path = self.make_backup()
        editor = self.open_settings()
        self.assertFalse(editor.backup_button.get_sensitive())
        editor.cash_suffix.set_text("My draft")
        with patch.object(ui.Gtk, "FileChooserDialog") as chooser, \
             patch.object(editor, "message", return_value=False) as confirm:
            dialog = chooser.return_value
            dialog.run.return_value = ui.Gtk.ResponseType.CANCEL
            editor.restore_button.clicked()
            self.assertEqual(chooser.call_args.kwargs["action"], ui.Gtk.FileChooserAction.OPEN)
            confirm.assert_not_called()
            dialog.run.return_value = ui.Gtk.ResponseType.OK
            dialog.get_filename.return_value = str(path)
            editor.restore_button.clicked()
            confirm.assert_called_once()
            self.assertEqual(editor.cash_suffix.get_text(), "My draft")
            confirm.return_value = True
            editor.restore_button.clicked()
        self.assertEqual(editor.cash_suffix.get_text(), "Available")
        self.assertFalse(editor.accounts.rows[0][0].get_visibility())
        self.assertFalse(editor.fund_grants.get_active())
        self.assertFalse(self.config.exists())
        editor.cancel.clicked()
        self.assertIsNone(self.saved_config)
        self.assertFalse(self.config.exists())

    def test_restore_from_damaged_configuration_rejects_bad_backup_then_saves(self):
        self.config.parent.mkdir()
        self.config.write_text("invalid")
        editor = self.open_settings()
        self.assertFalse(editor.save_button.get_sensitive())
        with patch.object(editor, "choose_file", return_value=self.large), \
             patch.object(editor, "message") as message:
            editor.restore_button.clicked()
            message.assert_called_once()
            self.assertFalse(editor.save_button.get_sensitive())
        path = self.make_backup()
        with patch.object(editor, "choose_file", return_value=path):
            editor.restore_button.clicked()
        self.assertEqual(self.config.read_text(), "invalid")
        self.assertTrue(editor.save_button.get_sensitive())
        editor.save_button.clicked()
        self.assertEqual(self.config.read_bytes(), path.read_bytes())
        self.assertEqual(self.saved_config["accounts"]["123456789"], "Assets:Saved")
