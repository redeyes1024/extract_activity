"""Local GTK interface for selecting, reviewing and exporting RBC statements."""

from configparser import Error as ConfigError
from pathlib import Path
from threading import Thread

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, GObject, Gtk, Pango

if __package__:
    from .launcher import APP_ID, APP_NAME, ICON, WINDOW_CLASS
    from .settings_page import SettingsPage
    from .widgets import button, label, line, page_heading, style
else:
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
NUMERIC = {
    "Value", "Price", "Amount", "Units", "Units you own (post)", "Total value ($)",
    "Opening", "Change", "Calculated closing", "Statement closing", "Difference",
    "Transactions", "Duplicates skipped",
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
    model = Gtk.ListStore(*([str] * len(columns)))
    view = table(model)
    for i, (key, title, width) in enumerate(columns):
        column(view, title, i, width, numeric=key in NUMERIC, expand=key == "Account")
        if key in NUMERIC:
            model.set_sort_func(i, compare_numbers, i)
    for record in records:
        model.append([str(record.get(key)) if record.get(key) is not None else ""
                      for key, _, _ in columns])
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
        self.add_button = button("Add PDFs", "list-add-symbolic", self.browse, "primary")
        self.add_csv = button("Add CSVs", "list-add-symbolic", lambda: self.browse(True), "primary")
        self.add_csv.set_tooltip_text("RBC Direct Investing activity exports (CAD)")
        self.remove_button = button("Remove", "edit-delete-symbolic", self.remove_selected)
        self.remove_button.set_tooltip_text("Remove selected files from this list (Delete)")
        heading = page_heading("Investment activity", "Choose RBC statements or Direct Investing activity.",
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
        self.empty = line(
            Gtk.Image.new_from_file(str(ASSETS / "documents.svg")),
            label("Drop PDF statements or Direct Investing CSVs here", "empty-title"),
            label("Process one file type at a time.", "subtitle"),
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
        return style(line(heading, style(line(panel), "panel"), footer, vertical=True, gap=21), "body")

    def update_selection(self):
        count = len(self.files)
        selected = self.view.get_selection().count_selected_rows()
        self.remove_button.set_sensitive(not self.busy and selected > 0)
        self.process_button.set_sensitive(not self.busy and count > 0)
        suffix = Path(self.files[0][2]).suffix.lower() if count else None
        self.add_button.set_sensitive(not self.busy and suffix != ".csv")
        self.add_csv.set_sensitive(not self.busy and suffix != ".pdf")
        self.settings_button.set_sensitive(not self.busy)
        self.empty.set_visible(not count)
        self.spinner.set_visible(self.busy)
        if not self.busy:
            total = size_text(sum(row[1] for row in self.files))
            summary = f"{count} {'file' if count == 1 else 'files'}  ·  {total}"
            self.summary.set_text(summary if count else "No files added")

    def browse(self, brokerage=False):
        dialog = Gtk.FileChooserDialog(title="Add Direct Investing activity" if brokerage else "Add RBC statements",
                                       transient_for=self.get_toplevel(),
                                       action=Gtk.FileChooserAction.OPEN)
        dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Add CSVs" if brokerage else "Add PDFs", Gtk.ResponseType.OK)
        dialog.set_select_multiple(True)
        dialog.set_default_response(Gtk.ResponseType.OK)
        file_filter = Gtk.FileFilter()
        file_filter.set_name("Direct Investing CSVs" if brokerage else "PDF statements")
        file_filter.add_pattern("*.[cC][sS][vV]" if brokerage else "*.[pP][dD][fF]")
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
                if path.suffix.lower() not in (".pdf", ".csv") or not path.is_file():
                    raise ValueError("Choose a local PDF or Direct Investing CSV.")
                if len(self.files) and Path(self.files[0][2]).suffix.lower() != path.suffix.lower():
                    raise ValueError("Process PDFs and CSVs separately.")
                size = path.stat().st_size
            except (OSError, ValueError) as error:
                errors.append(f"{path.name}: {error}")
                continue
            self.files.append([path.name, size, str(path), size_text(size), path.name.casefold(),
                               GLib.markup_escape_text(str(path))])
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
        self.update_selection()

    def start(self):
        if self.busy or not len(self.files):
            return
        paths = [Path(row[2]) for row in self.files]
        self.busy = True
        self.update_selection()
        self.spinner.start()
        self.view.set_sensitive(False)

        def progress(index, total, path):
            GLib.idle_add(self.summary.set_text, f"Processing {index} of {total}  ·  {path.name}")

        def run():
            try:
                batch = self.process_files(paths, progress=progress)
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
        page = self.results_page()
        self.pages.add_named(page, "results")
        page.show_all()
        self.pages.set_visible_child_name("results")
        self.first.get_style_context().remove_class("active")
        self.second.get_style_context().add_class("active")

    def results_page(self):
        batch = self.batch
        count = len(batch.files)
        passed = count - len(batch.errors)
        summary = f"{passed} of {count} {'file' if count == 1 else 'files'} passed"
        if batch.duplicates:
            noun = "duplicate" if batch.duplicates == 1 else "duplicates"
            summary += f"  ·  {batch.duplicates} {noun} skipped"
        report = button("Save report", "document-save-symbolic", lambda: self.save(report=True))
        if batch.brokerage:
            summary += f"  ·  {len(batch.contributions)} contributions excluded"
        heading = page_heading("Direct Investing" if batch.brokerage else "Processing results", summary, report)
        body = style(line(heading, vertical=True, gap=18), "body")
        if batch.errors:
            body.add(self.error_list())

        tabs = Gtk.Notebook(vexpand=True, scrollable=True)
        pages = [
            ("Transactions", batch.rows, TRANSACTIONS, "No transactions to download."),
            ("Reconciliation", batch.checks, BALANCES, "No balances found."),
        ]
        if batch.brokerage:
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
        for title, records, columns, empty in pages:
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
        self.download = button("Download CSV", "folder-download-symbolic",
                               self.save, "primary", "next")
        self.download.set_sensitive(bool(batch.rows))
        self.saved = label("", "success")
        self.saved.set_hexpand(True)
        self.saved.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        body.add(line(back, self.saved, self.download, gap=18))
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

    def save(self, report=False):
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
                f"The CSV will include {len(self.batch.rows)} rows from successful statements only. "
                "All files listed as excluded will be omitted.",
                "Save successful rows",
            ):
                return
        dialog = Gtk.FileChooserDialog(
            title="Save reconciliation report" if report else "Save GnuCash transactions",
            transient_for=self.get_toplevel(), action=Gtk.FileChooserAction.SAVE,
        )
        dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Save", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        name = "rbc_direct_investing" if self.batch.brokerage else "rbc_activity_extract"
        dialog.set_current_name(name + ("_reconciliation.csv" if report else ".csv"))
        while dialog.run() == Gtk.ResponseType.OK:
            path = Path(dialog.get_filename())
            if path.suffix.lower() != ".csv":
                path = path.with_name(path.name + ".csv")
            if path.exists() and not self.message(
                f"Replace {path.name}?", "The existing CSV will be replaced.", "Replace"
            ):
                continue
            try:
                self.batch.save(path, report=report, allow_partial=True)
            except (OSError, ValueError) as error:
                self.message("Could not save CSV", str(error))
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
    window = Gtk.Window(title=f"{APP_NAME} — RBC to GnuCash")
    window.set_default_size(1050, 690)
    window.set_size_request(760, 540)
    window.set_position(Gtk.WindowPosition.CENTER)
    window.connect("destroy", Gtk.main_quit)
    window.add(Extractor(process_files, edit_settings))
    window.show()
    Gtk.main()
    return 0
