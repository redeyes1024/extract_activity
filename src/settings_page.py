"""GTK form for editing the INI mappings in a separate draft."""

from configparser import Error as ConfigError
from datetime import date
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, GObject, Gtk, Pango

if __package__:
    from .configuration import ACTIONS, DEFAULT_INTEREST, GRANT_LABELS, SUN_FIELDS, InvalidSetting
    from .widgets import button, label, line, page_heading, style
else:
    from configuration import ACTIONS, DEFAULT_INTEREST, GRANT_LABELS, SUN_FIELDS, InvalidSetting
    from widgets import button, label, line, page_heading, style


def entry(text, placeholder, name):
    field = Gtk.Entry(text=text, placeholder_text=placeholder, hexpand=True)
    field.get_accessible().set_name(name)
    return field


def scroller(child):
    area = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
    area.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    area.set_overlay_scrolling(False)
    area.add(child)
    child.set_focus_vadjustment(area.get_vadjustment())
    return area


def reveal(widget):
    """Bring new or invalid rows into view after GTK lays out the active tab."""
    def focus():
        if not widget.get_mapped():
            return False
        widget.grab_focus()
        grid = widget.get_parent()
        if isinstance(grid, Gtk.Grid):
            allocation = widget.get_allocation()
            grid.get_focus_vadjustment().clamp_page(
                allocation.y, allocation.y + allocation.height
            )
        return False

    GLib.idle_add(focus)


class MappingTable(Gtk.Box):
    """Editable account or action rows, with controls outside the scrolling list."""

    def __init__(self, values, *, accounts=False, brokerage=False, etfs=False):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        style(self, "settings-tab")
        self.accounts = accounts or brokerage
        self.brokerage = brokerage
        self.etfs = etfs
        self.rows = []
        self.grid = Gtk.Grid(column_spacing=12, row_spacing=9, valign=Gtk.Align.START)
        if self.accounts:
            headers = ("RBC account number", "GnuCash parent account")
            if brokerage:
                headers += ("ETF distribution income",)
            self.show_numbers = Gtk.CheckButton(label="Show account numbers", hexpand=True)
            self.show_numbers.connect("toggled", self.toggle_numbers)
            toolbar = self.show_numbers
            caption = "Add account"
        elif etfs:
            headers = ("RBC symbol", "Path under each Direct Investing account")
            toolbar = label("Only add CAD ETFs. Create each security in GnuCash first.", "muted")
            toolbar.set_line_wrap(True)
            toolbar.set_hexpand(True)
            caption = "Add ETF"
        else:
            headers = ("RBC activity", "GnuCash action")
            toolbar = label("Spaces, hyphens and capitalization are ignored.", "muted")
            toolbar.set_hexpand(True)
            caption = "Add mapping"
        self.headers = headers
        self.add_button = button(caption, "list-add-symbolic", self.add_row)
        self.add(line(toolbar, self.add_button))
        for col, text in enumerate(headers):
            self.grid.attach(label(text, "field-title"), col, 0, 1, 1)
        self.add(scroller(self.grid))
        for row in values:
            self.append(*row)

    def toggle_numbers(self, check):
        for row in self.rows:
            row[0].set_visibility(check.get_active())

    def append(self, key, value, income=""):
        first = entry(key, "123456789" if self.accounts else "Activity from statement", self.headers[0])
        if self.accounts:
            first.set_hexpand(False)
            first.set_width_chars(17)
            first.set_input_purpose(Gtk.InputPurpose.DIGITS)
            first.set_visibility(self.show_numbers.get_active())
            second = entry(value, "Assets:Investments:TFSA", self.headers[1])
            if self.brokerage:
                second.set_width_chars(14)
                third = entry(income, "Income:Investments:TFSA:ETF Distributions", self.headers[2])
                third.set_width_chars(14)
        elif self.etfs:
            first.set_placeholder_text("XDV")
            first.set_hexpand(False)
            second = entry(value, "ETFs:XDV", self.headers[1])
        else:
            second = Gtk.ComboBoxText()
            second.set_size_request(180, -1)
            second.get_accessible().set_name(self.headers[1])
            options = list(ACTIONS)
            if value and value not in options:
                options.append(value)
            for option in options:
                second.append_text(option)
            second.set_active(options.index(value) if value else -1)
        row = (first, second, third) if self.brokerage else (first, second)
        remove = style(Gtk.Button.new_from_icon_name("edit-delete-symbolic", Gtk.IconSize.BUTTON),
                       "remove-row")
        remove.set_tooltip_text("Remove account" if self.accounts else "Remove mapping")
        remove.connect("clicked", lambda _: self.remove_row(row))
        self.rows.append(row)
        for index, widget in enumerate((*row, remove)):
            self.grid.attach(widget, index, len(self.rows), 1, 1)
        return first

    def add_row(self):
        first = self.append("", "" if self.accounts or self.etfs else "Buy")
        self.grid.show_all()
        reveal(first)

    def remove_row(self, row):
        index = self.rows.index(row)
        self.rows.pop(index)
        self.grid.remove_row(index + 1)

    def values(self):
        return [tuple(field.get_text() if isinstance(field, Gtk.Entry) else field.get_active_text()
                      for field in row) for row in self.rows]


class SettingsPage(Gtk.Box):
    def __init__(self, draft, on_close, message):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        style(self, "body", "settings")
        self.on_close = on_close
        self.message = message
        self.backup_button = button("Back up", "document-save-as-symbolic", self.backup)
        self.restore_button = button("Restore", "document-open-symbolic", self.restore)
        can_backup = draft.original is not None and not draft.load_failed
        self.backup_button.set_sensitive(can_backup)
        self.backup_button.set_tooltip_text("Save a copy of the last saved configuration."
                                            if can_backup else "Save your settings to enable backups.")
        self.restore_button.set_tooltip_text("Open a backup for review before saving.")
        self.add(page_heading("Settings", "Changes apply the next time you process statements.",
                              self.backup_button, self.restore_button))
        self.tabs = Gtk.Notebook(vexpand=True, scrollable=True)
        self.add(style(line(self.tabs), "panel"))

        self.cancel = button("Cancel", "go-previous-symbolic", lambda: self.on_close(False))
        self.save_button = button("Save changes", "object-select-symbolic", self.save, "primary", "next")
        self.status = label(str(draft.path), "muted")
        self.status.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.status.set_tooltip_text(str(draft.path))
        self.status.set_hexpand(True)
        self.add(line(self.cancel, self.status, self.save_button, gap=16))
        self.show_draft(draft)
        if draft.load_failed:
            self.show_status("Cannot read config.ini. Use Restore to load a backup.", error=True)

    def show_draft(self, draft):
        self.draft = draft
        self.invalid = None
        for page in self.tabs.get_children():
            page.destroy()
        self.accounts = MappingTable(draft.accounts, accounts=True)
        self.actions = MappingTable(draft.actions, accounts=False)
        self.tabs.append_page(self.accounts, Gtk.Label(label="PDF accounts"))
        self.tabs.append_page(self.actions, Gtk.Label(label="Transaction actions"))
        self.tabs.append_page(self.transfer_fields(), Gtk.Label(label="Transfers"))
        self.tabs.append_page(self.grant_fields(), Gtk.Label(label="RESP grants"))
        self.broker_accounts = MappingTable(draft.broker_accounts, brokerage=True)
        self.etfs = MappingTable(draft.etfs, etfs=True)
        self.tabs.append_page(self.broker_accounts, Gtk.Label(label="Direct Investing"))
        self.tabs.append_page(self.etfs, Gtk.Label(label="CAD ETFs"))
        self.tabs.append_page(self.sun_fields(), Gtk.Label(label="Sun Life"))
        self.tabs.append_page(self.mortgage_fields(), Gtk.Label(label="Mortgage"))
        self.tabs.set_sensitive(not draft.load_failed)
        self.save_button.set_sensitive(not draft.load_failed)
        self.tabs.show_all()
        self.tabs.set_current_page(0)
        self.initial_values = self.form_values()

    def show_status(self, text, *, error=False):
        self.status.set_text(text)
        self.status.set_tooltip_text(text)
        self.status.set_ellipsize(Pango.EllipsizeMode.NONE)
        self.status.set_line_wrap(True)
        self.status.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.status.set_max_width_chars(46)
        self.status.get_style_context().remove_class("success" if error else "problem-title")
        style(self.status, "problem-title" if error else "success")

    def choose_file(self, *, saving):
        dialog = Gtk.FileChooserDialog(
            title="Back up saved settings" if saving else "Restore settings from a backup",
            transient_for=self.get_toplevel(),
            action=Gtk.FileChooserAction.SAVE if saving else Gtk.FileChooserAction.OPEN,
        )
        dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL,
                           "Back up" if saving else "Open", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        ini = Gtk.FileFilter()
        ini.set_name("Configuration files (*.ini)")
        ini.add_pattern("*.[iI][nN][iI]")
        dialog.add_filter(ini)
        if saving:
            dialog.set_current_name(f"rbc-config-{date.today().isoformat()}.ini")
            note = Gtk.Label(label="Includes saved account numbers in plain text. Keep this file private.")
            note.show()
            dialog.set_extra_widget(note)
        else:
            other = Gtk.FileFilter()
            other.set_name("All files")
            other.add_pattern("*")
            dialog.add_filter(other)
        try:
            if dialog.run() == Gtk.ResponseType.OK:
                return Path(dialog.get_filename())
        finally:
            dialog.destroy()

    def backup(self):
        path = self.choose_file(saving=True)
        if path is None:
            return
        if path.suffix.lower() != ".ini":
            path = path.with_name(path.name + ".ini")
        try:
            try:
                self.draft.backup(path)
            except FileExistsError:
                if not self.message(f"Replace {path.name}?", "The existing file will be replaced.", "Replace"):
                    return
                self.draft.backup(path, overwrite=True)
        except (ValueError, OSError) as error:
            self.message("Could not save backup", str(error))
            return
        self.show_status(f"Backup saved to {path.name}")
        self.status.set_tooltip_text(str(path))

    def restore(self):
        path = self.choose_file(saving=False)
        if path is None:
            return
        try:
            candidate = self.draft.restore(path)
        except (ConfigError, UnicodeError):
            self.message("Could not restore settings", "Choose a valid UTF-8 INI backup.")
            return
        except (ValueError, OSError) as error:
            self.message("Could not restore settings", str(error))
            return
        if self.form_values() != self.initial_values and not self.message(
            "Discard unsaved edits?", "Loading the backup will replace the edits in this form.", "Load backup"
        ):
            return
        self.show_draft(candidate)
        self.show_status("Backup loaded. Review the settings and click Save changes to restore.")
        self.status.set_tooltip_text(str(path))

    def transfer_fields(self):
        form = style(Gtk.Grid(row_spacing=13, column_spacing=24, valign=Gtk.Align.START),
                     "settings-tab")
        self.cash_suffix = entry(self.draft.cash_suffix, "Cash", "Cash subaccount name")
        self.reinvest = entry(self.draft.reinvest, "Income:Dividends", "Fund distribution income")
        self.interest = entry(self.draft.interest, DEFAULT_INTEREST, "Savings interest income")
        for row, title, field in (
            (0, "Cash subaccount name", self.cash_suffix),
            (1, "Fund distribution income", self.reinvest),
            (2, "Savings interest income", self.interest),
        ):
            form.attach(label(title, "field-title"), 0, row, 1, 1)
            form.attach(field, 1, row, 1, 1)
        return scroller(form)

    def grant_fields(self):
        form = style(Gtk.Grid(row_spacing=10, column_spacing=24, valign=Gtk.Align.START),
                     "settings-tab")
        self.fund_grants = Gtk.CheckButton(label="Create a matching cash deposit for each grant purchase")
        self.fund_grants.set_active(self.draft.fund_grants)
        self.fund_grants.set_tooltip_text("Turn this off if you already record grant deposits in GnuCash.")
        form.attach(self.fund_grants, 0, 0, 2, 1)
        hint = label("Leave a numbered field blank to use the default income account.", "muted")
        hint.set_line_wrap(True)
        form.attach(hint, 0, 1, 2, 1)
        self.grant_account = entry(self.draft.grant_account, "Income:Education Grant", "Default income account")
        self.grant_accounts = {
            name: entry(self.draft.grant_accounts[name], "Use default income account", name)
            for name in GRANT_LABELS
        }
        fields = {"Default income account": self.grant_account, **self.grant_accounts}
        for row, (name, widget) in enumerate(fields.items(), 2):
            form.attach(label(name, "field-title"), 0, row, 1, 1)
            form.attach(widget, 1, row, 1, 1)
            self.fund_grants.bind_property("active", widget, "sensitive", GObject.BindingFlags.SYNC_CREATE)
        return scroller(form)

    def sun_fields(self):
        form = style(Gtk.Grid(row_spacing=12, column_spacing=20, valign=Gtk.Align.START),
                     "settings-tab")
        hint = label("Enter the fund name printed on your plan statement. For website imports, also enter "
                     "all four GnuCash accounts for contributions and purchases.", "muted")
        hint.set_line_wrap(True)
        hint.set_max_width_chars(75)
        form.attach(hint, 0, 0, 2, 1)
        self.sun_life = {}
        for row, (key, title) in enumerate(SUN_FIELDS.items(), 1):
            prompt = "Exact plan label" if key == "fund_name" else "Full GnuCash account path"
            field = self.sun_life[key] = entry(self.draft.sun_life[key], prompt, title)
            form.attach(label(title, "field-title"), 0, row, 1, 1)
            form.attach(field, 1, row, 1, 1)
        return scroller(form)

    def mortgage_fields(self):
        form = style(Gtk.Grid(row_spacing=12, column_spacing=20, valign=Gtk.Align.START),
                     "settings-tab")
        hint = label("Choose the expense account already used for chequing withdrawals. "
                     "Each adjustment credits that account and debits mortgage principal and interest.", "muted")
        hint.set_line_wrap(True)
        hint.set_max_width_chars(75)
        form.attach(hint, 0, 0, 2, 1)
        self.mortgage = {}
        for row, (key, title) in enumerate((("liability", "Mortgage liability"),
                                            ("clearing", "Existing withdrawals"),
                                            ("interest", "Interest expense")), 1):
            field = self.mortgage[key] = entry(self.draft.mortgage[key], "Full GnuCash account path", title)
            form.attach(label(title, "field-title"), 0, row, 1, 1)
            form.attach(field, 1, row, 1, 1)
        return scroller(form)

    def focus_error(self, error):
        if error.field.startswith("mortgage_"):
            self.tabs.set_current_page(7)
            widget = self.mortgage[error.field.removeprefix("mortgage_")]
        elif error.field in self.sun_life:
            self.tabs.set_current_page(6)
            widget = self.sun_life[error.field]
        elif error.field.startswith(("broker_", "etf_")):
            broker = error.field.startswith("broker_")
            self.tabs.set_current_page(4 if broker else 5)
            table = self.broker_accounts if broker else self.etfs
            fields = ("broker_number", "broker_parent", "broker_income") if broker else ("etf_symbol", "etf_path")
            widget = table.rows[error.row][fields.index(error.field)]
        elif error.field in ("number", "account", "label", "action"):
            account = error.field in ("number", "account")
            self.tabs.set_current_page(0 if account else 1)
            table = self.accounts if account else self.actions
            col = 0 if error.field in ("number", "label") else 1
            widget = table.rows[error.row][col] if error.row is not None else table.add_button
        else:
            self.tabs.set_current_page(3 if error.field in ("grant_account", "grant_accounts") else 2)
            if error.field == "grant_accounts":
                widget = self.grant_accounts[GRANT_LABELS[error.row]]
            else:
                widget = getattr(self, error.field)
        reveal(widget)
        self.invalid = style(widget, "invalid")

    def form_values(self):
        return {
            "accounts": self.accounts.values(),
            "broker_accounts": self.broker_accounts.values(),
            "etfs": self.etfs.values(),
            "mortgage": {key: field.get_text() for key, field in self.mortgage.items()},
            "sun_life": {key: field.get_text() for key, field in self.sun_life.items()},
            "actions": self.actions.values(),
            "cash_suffix": self.cash_suffix.get_text(),
            "reinvest": self.reinvest.get_text(),
            "interest": self.interest.get_text(),
            "grant_account": self.grant_account.get_text(),
            "grant_accounts": {name: widget.get_text() for name, widget in self.grant_accounts.items()},
            "fund_grants": self.fund_grants.get_active(),
        }

    def save(self):
        if self.invalid is not None:
            self.invalid.get_style_context().remove_class("invalid")
            self.invalid = None
        for field, value in self.form_values().items():
            setattr(self.draft, field, value)
        try:
            self.draft.save()
        except (ValueError, OSError, ConfigError) as error:
            if isinstance(error, InvalidSetting):
                self.focus_error(error)
            self.show_status(str(error), error=True)
            return
        self.on_close(True)
