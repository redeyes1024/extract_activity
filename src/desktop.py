"""Local GTK interface for selecting, reviewing and exporting investment activity."""

from configparser import Error as ConfigError
from pathlib import Path
from threading import Thread

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, GObject, Gtk, Pango

if __package__:
    from .performance_view import PerformanceView
    from .launcher import APP_ID, APP_NAME, ICON, WINDOW_CLASS
    from .settings_page import SettingsPage
    from .widgets import button, label, line, page_heading, style
else:
    from performance_view import PerformanceView
    from launcher import APP_ID, APP_NAME, ICON, WINDOW_CLASS
    from settings_page import SettingsPage
    from widgets import button, label, line, page_heading, style

ASSETS = Path(__file__).with_name("assets")
HISTORY = [
    ("Notes", "Notes", 520), ("Memo", "Memo", 355), ("Transfer Memo", "Transfer memo", 370),
]
TRANSACTIONS = [
    ("Date", "Date", 116), ("Action", "Action", 110), ("Fund code", "Fund", 96),
    ("Value", "Value ($)", 125), ("Price", "Price ($)", 112), ("Amount", "Units", 108),
    ("Account", "Account", 320), ("Trancfer Account", "Transfer account", 310),
    ("Description", "Description", 430), ("Units you own (post)", "Units held", 125),
    ("Total value ($)", "Total value ($)", 150), ("Fund name", "Fund name", 330),
    *HISTORY,
]
BALANCES = [
    ("Status", "Status", 130), ("Source PDF", "File name", 305),
    ("Account", "Account", 310), ("Measure", "Measure", 105),
    ("Opening", "Opening", 120), ("Change", "Change", 120),
    ("Calculated closing", "Calculated", 130), ("Statement closing", "Closing", 120),
    ("Difference", "Difference", 120), ("Closing date", "Closing date", 135),
    ("Transactions", "Transactions", 145), ("Duplicates skipped", "Duplicates", 130),
    ("Details", "Details", 475),
]
BROKER_TRADES = [
    ("Date", "Date", 114), ("Action", "Action", 124), ("Symbol", "ETF", 82),
    ("Value", "Value (CAD)", 130), ("Units", "Units", 92), ("Price", "Price (CAD)", 130),
    ("Account", "Account", 360), ("Transfer Account", "Transfer account", 360),
    ("Settlement Date", "Settlement", 128), ("Description", "Description", 350),
    *HISTORY,
]
SPLITS = [
    ("Transaction ID", "ID", 94), ("Date", "Date", 113), ("Action", "Action", 114),
    ("Account", "Account", 286), ("Amount", "Units or CAD", 124), ("Value", "Value (CAD)", 119),
    ("Price", "Price (CAD)", 125), ("Description", "Description", 350),
    ("Memo", "Memo", 340), ("Notes", "Notes", 510),
]
PORTFOLIO = [
    ("Account", "Account", 410), ("Measure", "Measure", 110),
    ("Change", "Net change", 130), ("Details", "Details", 335),
]
EXCLUSIONS = [
    ("Status", "Reason", 140), ("Date", "Activity date", 130),
    ("Settlement Date", "Settlement", 125), ("Value", "CAD", 110),
    ("Account", "Account", 390), ("Symbol", "ETF", 82),
    ("Source CSV", "File", 305), ("Details", "Details", 485),
]
SUN_TRANSACTIONS = [
    ("Date", "Date", 116), ("Role", "Contributor", 130), ("Value", "Value (CAD)", 136),
    ("Action", "Action", 105), ("Units", "Units", 118), ("Price", "Price (CAD)", 120),
    ("Account", "Account", 320), ("Transfer Account", "Transfer account", 340),
    ("Description", "Description", 390), ("Source", "Source", 290), *HISTORY,
]
SUN_CHECKS = [
    ("Status", "Status", 165), ("Date", "Date", 116),
    ("Member", "Member total", 148), ("Employer", "Employer", 132),
    ("Units", "Units", 118), ("Price", "Price (CAD)", 125),
    ("Source", "Source file", 278), ("Details", "Details", 470),
]
STATEMENT_BALANCES = [
    ("Date", "Date", 116), ("Status", "Statement", 125),
    ("Activity", "Activity", 158), ("Units", "Closing units", 143),
    ("Price", "CAD / unit", 122), ("Closing CAD", "Value (CAD)", 139),
    ("Opening CAD", "Jan 1 value", 140), ("Gain YTD", "Gain YTD", 132),
    ("Contributions", "Period CAD", 139), ("Member YTD", "Member YTD", 147),
    ("Voluntary YTD", "Of member, voluntary YTD", 210), ("Employer YTD", "Employer YTD", 150),
    ("Fund", "Fund", 240), ("Source", "Statement", 280),
    ("Details", "Details", 600),
]
BUY_COMPARISON = [
    ("Start", "From", 116), ("Date", "Through", 116), ("Activity", "Activity", 158),
    ("Units added", "Plan units added", 169), ("Units bought", "CSV units", 135),
    ("Unit diff", "Unit difference", 155), ("Member target", "Plan member", 144),
    ("Member buys", "CSV member", 143), ("Member buy diff", "Difference", 122),
    ("Employer target", "Plan employer", 155), ("Employer buys", "CSV employer", 153),
    ("Employer buy diff", "Difference", 122), ("Details", "Details", 600),
]
MORTGAGE_PAYMENTS = [
    ("Date", "Date", 120), ("Status", "Status", 124), ("Payment", "Regular", 105),
    ("Principal", "Principal", 104), ("Interest", "Interest", 100), ("Extra", "Extra principal", 142),
    ("Balance", "Remaining", 125), ("Opening", "Opening", 115), ("Difference", "Rounding", 108),
    ("Details", "Details", 530),
]
MORTGAGE_BALANCES = [
    ("Date", "Date", 120), ("Status", "Document", 120), ("Balance", "Principal owed", 145),
    ("Rate", "Rate %", 90), ("Payment", "Regular", 105), ("Next due", "Next due", 120),
    ("Maturity", "Renewal", 125), ("Opening", "Year opening", 130),
    ("Principal", "Year principal", 135), ("Extra", "Incl. extras", 115),
    ("Interest", "Year interest", 130), ("Source", "File", 340), ("Details", "Details", 450),
]
NUMERIC = {
    "Payment", "Principal", "Interest", "Extra", "Balance", "Rate",
    "Value", "Price", "Amount", "Units", "Units you own (post)", "Total value ($)",
    "Opening", "Change", "Calculated closing", "Statement closing", "Difference",
    "Transactions", "Duplicates skipped", "Member", "Employer",
    "Closing CAD", "Opening CAD", "Gain YTD", "Contributions", "Member YTD", "Employer YTD",
    "Voluntary YTD", "Units added", "Units bought", "Unit diff",
    "Member target", "Employer target", "Member buys", "Employer buys", "Member buy diff",
    "Employer buy diff", "Cash flow", "Closing", "Growth", "Personal", "Grants",
    "Transfers in", "Withdrawals", "Reinvested", "Other inflows", "XIRR %",
}


def app_icon(size):
    return GdkPixbuf.Pixbuf.new_from_file_at_scale(str(ICON), size, size, True)


def size_text(size):
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:,} B" if unit == "B" else f"{size:,.1f} {unit}"
        size /= 1024


def scroll(child):
    area = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
    area.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    area.add(child)
    return area


def table(model):
    view = Gtk.TreeView(model=model)
    view.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)
    view.set_enable_search(False)
    return view


def column(view, title, index, width, *, numeric=False, expand=False, sort_id=None):
    cell = Gtk.CellRendererText(xalign=1 if numeric else 0, xpad=8, ypad=11)
    cell.set_property("ellipsize", Pango.EllipsizeMode.END)
    col = Gtk.TreeViewColumn(title, cell, text=index)
    col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
    col.set_fixed_width(width)
    col.set_min_width(72)
    col.set_expand(expand)
    col.set_resizable(True)
    col.set_alignment(1 if numeric else 0)
    col.set_sort_column_id(index if sort_id is None else sort_id)
    view.append_column(col)


def preview(records, columns, empty):
    if not records:
        message = label(empty, "subtitle")
        message.set_halign(Gtk.Align.CENTER)
        return message
    has_details = any(key == "Details" for key, _, _ in columns)
    model = Gtk.ListStore(*([str] * (len(columns) + int(has_details))))
    view = table(model)
    for i, (key, title, width) in enumerate(columns):
        column(view, title, i, width, numeric=key in NUMERIC, expand=key == "Account")
        if key in NUMERIC:
            model.set_sort_func(i, compare_numbers, i)
        if key == "Details":
            view.set_tooltip_column(len(columns))
    for record in records:
        values = [str(record.get(key)) if record.get(key) is not None else ""
                  for key, _, _ in columns]
        if has_details:
            values.append(GLib.markup_escape_text(record.get("Details", "")))
        model.append(values)
    area = scroll(view)
    area.set_overlay_scrolling(False)
    return area


def compare_numbers(model, left, right, index):
    a = float(model[left][index] or "-inf")
    b = float(model[right][index] or "-inf")
    return (a > b) - (a < b)


class Extractor(Gtk.Box):
    def __init__(self, process_files, edit_settings):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.process_files = process_files
        self.edit_settings = edit_settings
        self.busy = False
        self.batch = None
        self.multi_split = True
        style(self, "extractor")
        self.first = self.step("1", "Statements")
        self.second = self.step("2", "Results")
        divider = style(Gtk.Box(valign=Gtk.Align.CENTER), "divider")
        title = label(APP_NAME, "brand")
        title.set_hexpand(True)
        mark = Gtk.Image.new_from_pixbuf(app_icon(36))
        self.settings_button = button("Settings", "emblem-system-symbolic",
                                      self.open_settings, "settings-button")
        self.navigation = line(self.first, divider, self.second, self.settings_button, gap=14)
        self.add(style(line(mark, title, self.navigation, gap=14), "bar"))
        self.pages = Gtk.Stack(homogeneous=False, vexpand=True)
        self.add(self.pages)
        self.pages.add_named(self.selection_page(), "files")
        self.show_all()
        self.go_back()

    @staticmethod
    def step(number, title):
        badge = label(number, "number")
        badge.set_xalign(0.5)
        badge.set_valign(Gtk.Align.CENTER)
        return style(line(badge, Gtk.Label(label=title), gap=7), "step")

    def open_settings(self):
        if self.busy or self.pages.get_child_by_name("settings"):
            return
        try:
            draft = self.edit_settings()
        except (OSError, ConfigError, ValueError) as error:
            self.message("Could not read settings", str(error))
            return
        self.previous_page = self.pages.get_visible_child_name()
        page = SettingsPage(draft, self.close_settings, self.message)
        self.pages.add_named(page, "settings")
        self.navigation.hide()
        page.show_all()
        self.pages.set_visible_child_name("settings")

    def close_settings(self, saved):
        editor = self.pages.get_child_by_name("settings")
        self.navigation.show()
        if saved:
            # Discard any preview generated from the old mappings, keeping the selection.
            self.go_back()
            self.summary.set_text("Settings saved. Process again to refresh results."
                                  if self.previous_page == "results" else "Settings saved.")
        else:
            self.pages.set_visible_child_name(self.previous_page)
        editor.destroy()

    def selection_page(self):
        self.source = Gtk.ComboBoxText()
        self.source.append("rbc", "RBC")
        self.source.append("sun", "Sun Life")
        self.source.set_active_id("rbc")
        self.source.get_accessible().set_name("Source")
        self.rbc_task = Gtk.ComboBoxText()
        self.rbc_task.append("rbc", "Investments")
        self.rbc_task.append("mortgage", "Mortgage")
        self.rbc_task.append("rbc-performance", "Performance")
        self.rbc_task.set_active_id("rbc")
        self.rbc_task.get_accessible().set_name("RBC task")
        self.rbc_task.connect("changed", self.change_source)
        self.sun_task = Gtk.ComboBoxText()
        self.sun_task.append("website", "Website activity")
        self.sun_task.append("statements", "Statement reconciliation")
        self.sun_task.append("sun-performance", "Performance")
        self.sun_task.set_active_id("website")
        self.sun_task.get_accessible().set_name("Sun Life task")
        self.source.connect("changed", self.change_source)
        self.sun_task.connect("changed", self.change_source)
        self.from_date = Gtk.Entry(placeholder_text="YYYY-MM-DD", width_chars=12)
        self.from_date.get_accessible().set_name("Sun Life purchases from")
        self.include_unpaired = Gtk.CheckButton(label="Include verified single contributors")
        self.include_unpaired.set_tooltip_text(
            "Include all dates with only a member or only an employer after verifying the website copy.")
        self.from_date.connect("changed", lambda _: self.include_unpaired.set_active(False))
        self.range_box = line(label("Purchases from", "field-title"), self.from_date,
                              self.include_unpaired, gap=14)
        self.mortgage_start = Gtk.Entry(placeholder_text="YYYY-MM-DD", width_chars=12)
        self.mortgage_start.get_accessible().set_name("First date to allocate")
        self.provisional = Gtk.CheckButton(label="Include provisional payments")
        self.provisional.set_tooltip_text("Include recorded withdrawals after the last RBC balance. "
                                          "You may need a later interest correction.")
        self.mortgage_start.connect("changed", self.change_mortgage_date)
        self.mortgage_range = line(label("Allocate from", "field-title"), self.mortgage_start,
                                   self.provisional, gap=14)
        self.source_hint = label("", "subtitle")
        self.source_hint.set_line_wrap(True)
        self.source_hint.set_hexpand(True)
        source_bar = line(label("Source", "field-title"), self.source, self.rbc_task, self.sun_task,
                          self.source_hint, gap=14)
        self.add_button = button("Add PDFs", "list-add-symbolic", self.browse, "primary")
        self.add_csv = button("Add CSVs", "list-add-symbolic", lambda: self.browse(True), "primary")
        self.remove_button = button("Remove", "edit-delete-symbolic", self.remove_selected)
        self.remove_button.set_tooltip_text("Remove selected files from this list (Delete)")
        heading = page_heading("Activity files", "Choose a source, then add your files.",
                               self.remove_button, self.add_button, self.add_csv)
        # Use the original byte count for sorting and keep the path separate from the name.
        self.files = Gtk.ListStore(str, GObject.TYPE_UINT64, str, str, str, str)
        self.view = table(self.files)
        self.view.set_tooltip_column(5)
        column(self.view, "File name", 0, 275, expand=True, sort_id=4)
        column(self.view, "Size", 3, 164, numeric=True, sort_id=1)
        self.files.set_sort_column_id(4, Gtk.SortType.ASCENDING)
        selection = self.view.get_selection()
        selection.set_mode(Gtk.SelectionMode.MULTIPLE)
        selection.connect("changed", lambda _: self.update_selection())
        self.view.connect("key-press-event", self.key_press)
        panel = Gtk.Overlay(vexpand=True)
        panel.add(scroll(self.view))
        self.drop_hint = label("", "empty-title")
        self.empty = line(
            Gtk.Image.new_from_file(str(ASSETS / "documents.svg")),
            self.drop_hint,
            label("You can also use the buttons above.", "subtitle"),
            vertical=True, gap=9,
        )
        for child in self.empty:
            child.set_halign(Gtk.Align.CENTER)
        self.empty.set_valign(Gtk.Align.CENTER)
        self.empty.set_margin_top(35)
        panel.add_overlay(self.empty)
        panel.set_overlay_pass_through(self.empty, True)
        panel.drag_dest_set(Gtk.DestDefaults.ALL, [], Gdk.DragAction.COPY)
        panel.drag_dest_add_uri_targets()
        panel.connect("drag-data-received", self.drop_files)

        self.summary = label("", "footnote")
        self.summary.set_hexpand(True)
        self.summary.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.spinner = Gtk.Spinner()
        self.process_button = button("Process", "go-next-symbolic", self.start,
                                     "primary", "next", trailing=True)
        footer = line(self.spinner, self.summary, self.process_button)
        return style(line(heading, source_bar, self.range_box, self.mortgage_range,
                          style(line(panel), "panel"),
                          footer, vertical=True, gap=18), "body")

    @property
    def mode(self):
        task = self.sun_task if self.source.get_active_id() == "sun" else self.rbc_task
        return task.get_active_id()

    def change_mortgage_date(self, widget):
        self.provisional.set_active(False)
        self.update_selection()

    def change_source(self, widget):
        if widget is self.source:
            self.sun_task.set_active_id("website")
            self.rbc_task.set_active_id("rbc")
        self.include_unpaired.set_active(False)
        self.provisional.set_active(False)
        self.update_selection()

    def update_selection(self):
        count = len(self.files)
        selected = self.view.get_selection().count_selected_rows()
        self.remove_button.set_sensitive(not self.busy and selected > 0)
        website = self.mode == "website"
        review = self.mode in ("statements", "sun-performance")
        rbc_performance = self.mode == "rbc-performance"
        has_pdf = any(Path(row[2]).suffix.lower() == ".pdf" for row in self.files)
        mortgage = self.mode == "mortgage"
        allocating = mortgage and any(Path(row[2]).suffix.lower() == ".csv" for row in self.files)
        self.rbc_task.set_visible(not (website or review))
        self.rbc_task.set_sensitive(not self.busy and not count)
        self.mortgage_range.set_visible(allocating)
        self.mortgage_range.set_sensitive(not self.busy)
        needs_date = allocating and not self.mortgage_start.get_text().strip()
        self.process_button.set_sensitive(not self.busy and bool(count) and not needs_date
                                          and (not (review or mortgage or rbc_performance) or has_pdf))
        self.source.set_sensitive(not self.busy and not count)
        self.source.set_tooltip_text("Remove all files to switch sources." if count else None)
        self.sun_task.set_visible(website or review)
        self.sun_task.set_sensitive(not self.busy and not has_pdf)
        self.sun_task.set_tooltip_text("Remove the plan PDFs to switch tasks." if has_pdf else None)
        self.range_box.set_visible(website and bool(count))
        self.range_box.set_sensitive(not self.busy)
        if not count:
            self.from_date.set_text("")
            if self.mortgage_start.get_text():
                self.mortgage_start.set_text("")
        if rbc_performance:
            hint = "Add consecutive investment PDFs for returns, grants and growth by portfolio."
            drop = "Drop RBC investment statements here"
            csv_hint = ""
        elif self.mode == "sun-performance":
            hint = "Add plan PDFs for balances and website CSVs for dated returns."
            drop = "Drop Sun Life statements and website activity here"
            csv_hint = "Website contributions supply the dates needed for XIRR"
        elif mortgage:
            hint = "Review mortgage PDFs. Add chequing CSVs to split recorded payments."
            drop = "Drop RBC mortgage PDFs and optional chequing CSVs here"
            csv_hint = "RBC chequing export or a Date,Payment list"
        elif website:
            hint = "Each contribution creates a cash deposit and a fund purchase."
            drop = "Drop Sun Life website CSVs here"
            csv_hint = "Original website copy or cleaned Sun Life activity"
        elif review:
            hint = "Add plan PDFs and optional website CSVs to check purchases and save closing prices."
            drop = "Drop Sun Life plan statements here"
            csv_hint = "Optional website activity for comparison"
        else:
            hint = "Investment statements (PDF) or Direct Investing activity (CSV)."
            drop = "Drop PDF statements or Direct Investing CSVs here"
            csv_hint = "RBC Direct Investing activity (CAD)"
        self.drop_hint.set_text(drop)
        self.source_hint.set_text(hint)
        self.add_button.set_visible(not website)
        self.add_button.set_sensitive(not self.busy and not website and (review or mortgage or not count or has_pdf))
        self.add_button.set_tooltip_text("RBC mortgage documents" if mortgage else
                                         "Sun Life plan statements" if review else "RBC investment statements")
        self.add_csv.set_visible(not rbc_performance)
        self.add_csv.set_sensitive(not self.busy and not rbc_performance and (review or mortgage or not has_pdf))
        self.add_csv.set_tooltip_text(csv_hint)
        self.settings_button.set_sensitive(not self.busy)
        self.empty.set_visible(not count)
        self.spinner.set_visible(self.busy)
        if not self.busy:
            total = size_text(sum(row[1] for row in self.files))
            summary = f"{count} {'file' if count == 1 else 'files'}  ·  {total}"
            if mortgage and count and not has_pdf:
                summary += "  ·  Add a mortgage PDF"
            elif needs_date:
                summary += "  ·  Enter the first date to allocate"
            elif count and review and not has_pdf:
                summary += "  ·  Add a plan PDF to reconcile"
            self.summary.set_text(summary if count else "No files added")

    def browse(self, csv_file=False):
        if self.mode == "mortgage":
            title = "Add chequing withdrawals" if csv_file else "Add RBC mortgage documents"
        elif self.mode == "website":
            title = "Add Sun Life website activity"
        elif self.mode in ("statements", "sun-performance"):
            title = "Compare Sun Life activity" if csv_file else "Add Sun Life plan statements"
        else:
            title = "Add Direct Investing activity" if csv_file else "Add RBC statements"
        dialog = Gtk.FileChooserDialog(title=title,
                                       transient_for=self.get_toplevel(),
                                       action=Gtk.FileChooserAction.OPEN)
        dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Add CSVs" if csv_file else "Add PDFs", Gtk.ResponseType.OK)
        dialog.set_select_multiple(True)
        dialog.set_default_response(Gtk.ResponseType.OK)
        file_filter = Gtk.FileFilter()
        file_filter.set_name("Activity CSVs" if csv_file else "PDF statements")
        file_filter.add_pattern("*.[cC][sS][vV]" if csv_file else "*.[pP][dD][fF]")
        dialog.add_filter(file_filter)
        paths = dialog.get_filenames() if dialog.run() == Gtk.ResponseType.OK else []
        dialog.destroy()
        self.add_files(paths)

    def drop_files(self, widget, context, x, y, data, info, time):
        from gi.repository import Gio
        paths = [Gio.File.new_for_uri(uri).get_path() for uri in data.get_uris()]
        self.add_files([path for path in paths if path])

    def add_files(self, paths):
        if self.busy:
            return
        known = {row[2] for row in self.files}
        errors = []
        for filename in paths:
            path = Path(filename).absolute()
            if str(path) in known:
                continue
            try:
                if self.mode == "rbc-performance" and path.suffix.lower() != ".pdf":
                    raise ValueError("RBC performance needs investment statement PDFs.")
                if self.mode == "website" and path.suffix.lower() != ".csv":
                    raise ValueError("Choose a Sun Life website activity CSV.")
                if path.suffix.lower() not in (".pdf", ".csv") or not path.is_file():
                    raise ValueError("Choose a local PDF or activity CSV.")
                if (self.mode not in ("statements", "mortgage", "sun-performance") and len(self.files)
                        and Path(self.files[0][2]).suffix.lower() != path.suffix.lower()):
                    raise ValueError("Process PDFs and CSVs separately.")
                size = path.stat().st_size
            except (OSError, ValueError) as error:
                errors.append(f"{path.name}: {error}")
                continue
            self.files.append([path.name, size, str(path), size_text(size), path.name.casefold(),
                               GLib.markup_escape_text(str(path))])
            self.include_unpaired.set_active(False)
            self.provisional.set_active(False)
            known.add(str(path))
        self.update_selection()
        if errors:
            self.message("Some files could not be added", "\n".join(errors))

    def key_press(self, widget, event):
        if event.keyval in (Gdk.KEY_Delete, Gdk.KEY_BackSpace):
            self.remove_selected()
            return True
        return False

    def remove_selected(self):
        if self.busy:
            return
        store, selected = self.view.get_selection().get_selected_rows()
        for index in reversed(selected):
            store.remove(store.get_iter(index))
        self.include_unpaired.set_active(False)
        self.provisional.set_active(False)
        self.update_selection()

    def start(self):
        if self.busy or not len(self.files):
            return
        paths = [Path(row[2]) for row in self.files]
        options = {}
        if self.mode in ("rbc-performance", "sun-performance"):
            options["performance"] = self.source.get_active_id()
        elif self.mode == "mortgage":
            options["mortgage"] = True
            options["from_date"] = self.mortgage_start.get_text().strip() or None
            options["provisional"] = self.provisional.get_active()
        elif self.mode == "statements":
            options["statements"] = True
        elif self.mode == "website":
            options["website"] = True
            options["include_unpaired"] = self.include_unpaired.get_active()
            options["from_date"] = self.from_date.get_text().strip() or None
        self.busy = True
        self.update_selection()
        self.spinner.start()
        self.view.set_sensitive(False)

        def progress(index, total, path):
            GLib.idle_add(self.summary.set_text, f"Processing {index} of {total}  ·  {path.name}")

        def run():
            try:
                batch = self.process_files(paths, progress=progress, **options)
            except Exception as error:
                GLib.idle_add(self.finish, None, str(error) or type(error).__name__)
            else:
                GLib.idle_add(self.finish, batch)

        Thread(target=run, daemon=True).start()

    def finish(self, batch, error=None):
        self.busy = False
        self.spinner.stop()
        self.view.set_sensitive(True)
        self.update_selection()
        if error:
            self.message("Could not process statements", error)
            return
        self.batch = batch
        try:
            page = self.results_page()
        except ValueError as exc:
            self.batch = None
            self.message("Could not prepare transactions", str(exc))
            return
        self.pages.add_named(page, "results")
        page.show_all()
        self.pages.set_visible_child_name("results")
        self.first.get_style_context().remove_class("active")
        self.second.get_style_context().add_class("active")

    def results_page(self):
        batch = self.batch
        if batch.performance:
            self.performance_view = PerformanceView(batch, preview)
            back = button("Back", "go-previous-symbolic", self.go_back)
            self.download = button("Save CSV", "document-save-symbolic", lambda: self.save(report=True))
            self.download.set_tooltip_text("Review CSV for all selected portfolios and periods")
            self.save_html = button("Save HTML", "web-browser-symbolic",
                                    lambda: self.save(report=True, extension=".html"))
            self.save_pdf = button("Save PDF", "document-save-symbolic",
                                   lambda: self.save(report=True, extension=".pdf"), "primary", "next")
            for control in (self.save_html, self.save_pdf):
                control.set_sensitive(bool(batch.portfolios))
                control.set_tooltip_text("Export the displayed portfolio through the selected date")
            self.saved = label("", "success")
            self.saved.set_hexpand(True)
            self.saved.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            content = [self.error_list()] if batch.errors else []
            return style(line(*content, self.performance_view,
                              line(back, self.saved, self.download, self.save_html, self.save_pdf, gap=10),
                              vertical=True, gap=14), "body")
        count = len(batch.files)
        passed = count - len(batch.errors)
        summary = f"{passed} of {count} {'file' if count == 1 else 'files'} passed"
        if batch.duplicates:
            noun = "duplicate" if batch.duplicates == 1 else "duplicates"
            summary += f"  ·  {batch.duplicates} {noun} skipped"
        report = button("Save report", "document-save-symbolic", lambda: self.save(report=True))
        if batch.brokerage:
            excluded = len(batch.contributions)
            summary += f"  ·  {excluded} {'contribution' if excluded == 1 else 'contributions'} excluded"
        title = "Direct Investing" if batch.brokerage else "Processing results"
        review = batch.sun_life == "statements"
        if batch.mortgage:
            title = "RBC mortgage"
            summary += f"  ·  {len(batch.rows)} withdrawals to allocate"
        elif review:
            title = "Sun Life statements"
            attention = sum(r["Status"] == "Review" for r in batch.checks)
            summary = (f"{len(batch.prices)} closing prices  ·  {attention} to review"
                       f"  ·  {len(batch.errors)} file errors")
        elif batch.sun_life == "website":
            title = "Sun Life website"
            held = sum(c["Status"] == "Held" for c in batch.checks)
            skipped = sum(c["Status"] == "Before range" for c in batch.checks)
            if held:
                summary += f"  ·  {held} held for review"
            if skipped:
                summary += f"  ·  {skipped} before range"
        heading = page_heading(title, summary, report)
        body = style(line(heading, vertical=True, gap=18), "body")
        if batch.errors:
            body.add(self.error_list())

        tabs = Gtk.Notebook(vexpand=True, scrollable=True)
        pages = [
            ("Transactions", batch.rows, TRANSACTIONS, "No transactions to download."),
            ("Reconciliation", batch.checks, BALANCES, "No balances found."),
        ]
        if batch.mortgage:
            payments = [r for r in batch.checks if r["Status"] in ("Estimate", "Matched", "Provisional")]
            balances = [r for r in batch.checks if r["Status"] in ("Annual", "Disclosure")]
            projections = [r for r in batch.checks if r["Status"] == "Forecast"]
            pages = [("RBC balances", sorted(balances, key=lambda r: r["Date"]), MORTGAGE_BALANCES,
                      "No valid mortgage documents.")]
            if payments:
                pages.insert(0, ("Payments", payments, MORTGAGE_PAYMENTS, ""))
            if batch.rows:
                pages.append(("GnuCash splits", batch.splits(), SPLITS, ""))
            if projections:
                pages.append(("Forecast", projections, MORTGAGE_PAYMENTS, ""))
            note = batch.mortgage_summary
            if payments:
                note += "\nSplits are estimates. Matched dates agree with an RBC balance. "
                if batch.rows:
                    note += "Use NActivityMulti only for withdrawals already in " + batch.rows[0]["Transfer Account"] + "."
            if projections:
                note += " Forecast excludes extra payments and is never imported."
            info = label(note.strip(), "muted")
            info.set_line_wrap(True)
            info.set_max_width_chars(105)
            body.add(info)
        elif review:
            periods = [r for r in batch.checks if "Price" in r]
            notices = [r for r in batch.checks if r.get("Details")]
            pages = [
                ("Statements", periods, STATEMENT_BALANCES, "No valid statements."),
                ("Purchases", periods, BUY_COMPARISON, "No activity comparison."),
                ("Review", notices, [("Status", "Status", 150), ("Date", "Through", 120),
                                     ("Details", "Details", 650), ("Source", "Source file", 290)],
                 "No issues or exclusions."),
            ]
            info = label("Differences show website purchases minus statement totals. "
                         "Save prices for GnuCash’s price importer. No transactions are created.", "muted")
            info.set_line_wrap(True)
            body.add(info)
        elif batch.sun_life == "website":
            trades = [dict(row, Units=row["Amount"] if row["Price"] else "") for row in batch.rows]
            pages = [
                ("Transactions", trades, SUN_TRANSACTIONS, "No transactions to download."),
                ("Activity", batch.checks, SUN_CHECKS, "No checks found."),
            ]
            note = ("Deposits and purchases use the posting date. Exclude previously recorded contributions. "
                    "Use the price importer for purchase prices.")
            info = label(batch.sun_summary() + "\n" + note, "muted")
            info.set_line_wrap(True)
            body.add(info)
        elif batch.brokerage:
            trades = [dict(row, Units=row["Amount"] if row["Price"] else "") for row in batch.rows]
            changes = [row for row in batch.checks if row["Status"] == "Activity"]
            pages = [
                ("Transactions", trades, BROKER_TRADES, "No transactions to download."),
                ("Portfolio changes", changes, PORTFOLIO, "No activity found."),
                ("Excluded", batch.excluded, EXCLUSIONS, "No rows excluded."),
            ]
            note = label("Changes include contributions. Check excluded transfers against chequing "
                         "and verify the date range against previous imports.", "muted")
            note.set_line_wrap(True)
            body.add(note)
        if not review and not batch.mortgage and batch.rows:
            self.format_picker = Gtk.ComboBoxText()
            self.format_picker.get_accessible().set_name("GnuCash CSV format")
            self.format_picker.append("multi", "Multi-split · NActivityMulti")
            self.format_picker.append("single", "Single line · NActivityParser")
            self.format_picker.set_active_id("multi" if self.multi_split else "single")
            splits = batch.splits()
            count = len({row["Transaction ID"] for row in splits})
            hint = label("", "muted")
            hint.set_line_wrap(True)
            hint.set_hexpand(True)
            body.add(line(self.format_picker, hint, gap=14))
            split_view = preview(splits, SPLITS, "")
            split_view.show_all()
            split_view.set_no_show_all(True)

            def change_format(combo):
                self.multi_split = combo.get_active_id() == "multi"
                split_view.set_visible(self.multi_split)
                if self.multi_split:
                    noun = "transaction" if count == 1 else "transactions"
                    hint.set_text(f"{count} {noun} in {len(splits)} splits. "
                                  "Enable Multi-split in GnuCash. Import only one format.")
                elif batch.brokerage:
                    hint.set_text("Advanced Portfolio can miss ETF income in this format. "
                                  "Import only one format.")
                else:
                    hint.set_text("Keep Multi-split off in GnuCash. Import only one format.")

            self.format_picker.connect("changed", change_format)
            change_format(self.format_picker)
            tabs.append_page(split_view, Gtk.Label(label=f"GnuCash splits ({len(splits)})"))
        for title, records, columns, empty in pages:
            if title == "Transactions" and batch.brokerage:
                title = "RBC activity"
            tabs.append_page(preview(records, columns, empty),
                             Gtk.Label(label=f"{title} ({len(records)})"))
        if batch.capital_returns:
            columns = [("Date", "Date", 116), ("Value", "CAD", 95),
                       ("Account", "Fund account", 320), ("Source PDF", "File name", 305)]
            note = label("Review these cost adjustments separately. They are excluded from the import CSV.",
                         "muted")
            note.set_line_wrap(True)
            note.set_margin_start(12)
            note.set_margin_top(10)
            capital = line(note, preview(batch.capital_returns, columns, ""), vertical=True)
            tabs.append_page(capital, Gtk.Label(label=f"Return of capital ({len(batch.capital_returns)})"))
        body.add(style(line(tabs), "panel"))
        back = button("Back", "go-previous-symbolic", self.go_back)
        self.download = button("Save prices" if review else "Download CSV", "folder-download-symbolic",
                               self.save, "primary", "next")
        self.download.set_sensitive(bool(batch.prices and not batch.errors) if review else bool(batch.rows))
        self.saved = label("", "success")
        self.saved.set_hexpand(True)
        self.saved.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        actions = []
        if batch.sun_life == "website":
            self.save_prices = button("Save purchase prices", "document-save-symbolic",
                                      lambda: self.save(prices=True))
            self.save_prices.set_sensitive(bool(batch.prices and not batch.errors))
            actions.append(self.save_prices)
        body.add(line(back, self.saved, *actions, self.download, gap=18))
        return body

    def error_list(self):
        errors = self.batch.errors
        title = label(f"{len(errors)} {'file' if len(errors) == 1 else 'files'} excluded from export",
                      "problem-title")
        messages = label("", "problem-text")
        messages.set_selectable(True)
        messages.set_line_wrap(True)
        messages.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        messages.set_max_width_chars(80)
        messages.set_markup("\n".join(
            f"<b>{GLib.markup_escape_text(str(path))}</b>  —  {GLib.markup_escape_text(error)}"
            for path, error in errors.items()
        ))
        area = scroll(messages)
        area.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        area.set_vexpand(False)
        area.set_max_content_height(98)
        area.set_propagate_natural_height(True)
        return style(line(title, area, vertical=True, gap=5), "problems")

    def go_back(self):
        self.pages.set_visible_child_name("files")
        results = self.pages.get_child_by_name("results")
        if results:
            results.destroy()
        self.batch = None
        self.performance_view = None
        self.first.get_style_context().add_class("active")
        self.second.get_style_context().remove_class("active")
        self.update_selection()

    def message(self, title, detail, confirm=None):
        dialog = Gtk.MessageDialog(
            transient_for=self.get_toplevel(), modal=True, text=title,
            message_type=Gtk.MessageType.WARNING if confirm else Gtk.MessageType.ERROR,
        )
        dialog.format_secondary_text(detail)
        if confirm:
            dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, confirm, Gtk.ResponseType.OK)
            dialog.set_default_response(Gtk.ResponseType.CANCEL)
        else:
            dialog.add_button("Close", Gtk.ResponseType.CLOSE)
        accepted = dialog.run() == Gtk.ResponseType.OK
        dialog.destroy()
        return accepted

    def save(self, report=False, prices=False, extension=".csv"):
        visual = extension in (".html", ".pdf")
        kind = extension[1:].upper()
        prices = prices or (not report and self.batch.sun_life == "statements")
        multi_split = (self.multi_split or self.batch.mortgage) and not report and not prices
        if self.batch.mortgage and not report:
            if not self.batch.rows or not self.message(
                "Are these withdrawals already recorded?",
                f"Check that each payment is in {self.batch.rows[0]['Transfer Account']} and has not "
                "already been allocated. The CSV reclassifies those payments without touching chequing. "
                "Use the NActivityMulti preset.",
                "Save adjustments",
            ):
                return
        if not report and not prices and self.batch.sun_life == "website":
            if not self.message(
                "Are these contributions new?",
                "Each contribution creates a cash deposit and a fund purchase. "
                "Exclude contributions already recorded in GnuCash before saving.",
                "Save deposits and buys",
            ):
                return
        if not report and self.batch.contributions:
            if not self.message(
                "Have you recorded the contributions in GnuCash?",
                "The transfers listed under Excluded will stay out of the CSV. "
                "Check each one against chequing using its amount and activity or settlement date.",
                "Transfers verified",
            ):
                return
        if not report and self.batch.errors:
            if not self.message(
                "Download a partial export?",
                "The CSV will include activity from successful files only. "
                "All files listed as excluded will be omitted.",
                "Save successful rows",
            ):
                return
        price_title = "Save purchase prices" if self.batch.sun_life == "website" else "Save closing prices"
        title = price_title if prices else "Save reconciliation report" if report else "Save GnuCash transactions"
        if self.batch.performance:
            title = f"Save performance report as {kind}"
        dialog = Gtk.FileChooserDialog(
            title=title,
            transient_for=self.get_toplevel(), action=Gtk.FileChooserAction.SAVE,
        )
        dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Save", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        name = "rbc_direct_investing" if self.batch.brokerage else "rbc_activity_extract"
        if self.batch.performance:
            name = ("rbc" if self.batch.performance == "rbc" else "sun_life") + "_performance"
        elif self.batch.mortgage:
            name = "rbc_mortgage"
        elif self.batch.sun_life:
            name = "sun_life_" + self.batch.sun_life
        if prices:
            name = "sun_life_purchase_prices" if self.batch.sun_life == "website" else "sun_life_prices"
        if multi_split:
            name += "_multi"
        options = {}
        if visual:
            view = self.performance_view
            options = {"portfolio": view.portfolio, "as_of": view.end}
            account = view.portfolio.name.removeprefix("Assets:Investments:")
            slug = "".join(c if c.isalnum() else "-" for c in account).strip("-")[:85]
            name = f"{name}-{slug}-{view.end}"
        elif report and not self.batch.performance:
            name += "_reconciliation"
        dialog.set_current_name(name + extension)
        while dialog.run() == Gtk.ResponseType.OK:
            path = Path(dialog.get_filename())
            if path.suffix.lower() != extension:
                path = path.with_name(path.name + extension)
            if path.exists() and not self.message(
                f"Replace {path.name}?", f"The existing {kind} will be replaced.", "Replace"
            ):
                continue
            try:
                self.batch.save(path, report=report, prices=prices, allow_partial=True,
                                multi_split=multi_split, **options)
            except (OSError, ValueError) as error:
                self.message(f"Could not save {kind}", str(error))
                continue
            self.saved.set_text(f"Saved to {path}")
            self.saved.set_tooltip_text(str(path))
            break
        dialog.destroy()


def apply_style():
    provider = Gtk.CssProvider()
    provider.load_from_path(str(ASSETS / "desktop.css"))
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


def launch(process_files, edit_settings):
    GLib.set_prgname(APP_ID)
    GLib.set_application_name(APP_NAME)
    Gdk.set_program_class(WINDOW_CLASS)
    if not Gtk.init_check([])[0]:
        raise SystemExit("A desktop display is required. Use --help for command-line options.")
    apply_style()
    Gtk.Window.set_default_icon_list([app_icon(size) for size in (16, 24, 32, 48, 64, 128, 256)])
    window = Gtk.Window(title=f"{APP_NAME} — Investment activity to GnuCash")
    window.set_default_size(1050, 690)
    window.set_size_request(760, 540)
    window.set_position(Gtk.WindowPosition.CENTER)
    window.connect("destroy", Gtk.main_quit)
    window.add(Extractor(process_files, edit_settings))
    window.show()
    Gtk.main()
    return 0
