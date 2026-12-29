"""Statement performance dashboard for GTK. Does not open any books."""

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

if __package__:
    from .performance_report import Composition, breakdown_data, chart_data, draw_chart, draw_composition, rate
    from .widgets import label, line, style
else:
    from performance_report import Composition, breakdown_data, chart_data, draw_chart, draw_composition, rate
    from widgets import label, line, style


HISTORY = [
    ("Date", "Through", 120), ("Closing", "Value", 125), ("Growth", "Growth", 105),
    ("Personal", "Personal", 108), ("Grants", "Grants", 98), ("Employer", "Employer", 104),
    ("Reinvested", "Reinvested", 120), ("Withdrawals", "Withdrawals", 120),
    ("Transfers in", "Transfers in", 120), ("Other inflows", "Other inflows", 140),
    ("Start", "Opening date", 133), ("Opening", "Opening", 115), ("Source", "Statement", 300),
]
ACTIVITY = [
    ("Date", "Date", 120), ("Category", "Category", 144), ("Activity", "Activity", 215),
    ("Amount", "Amount", 111), ("Cash flow", "XIRR cash flow", 145), ("Source", "Statement", 335),
]
CHECKS = [("Date", "Through", 115), ("Period", "Period", 116), ("Status", "Status", 126),
          ("Details", "Details", 575), ("Source", "File", 300)]


def chart(portfolio, end, rates=False):
    segments = chart_data(portfolio, end, rates)
    if not segments:
        view = label("No complete year with dated cash flows. See Review for coverage.", "muted")
        view.set_halign(Gtk.Align.CENTER)
        return view
    try:
        gi.require_foreign("cairo")
    except ImportError:
        return label("Charts require python3-gi-cairo. See the other tabs for values.", "muted")
    area = Gtk.DrawingArea(hexpand=True, vexpand=True)
    area.set_size_request(380, 135)
    area.get_accessible().set_name("Trailing one-year returns" if rates else "Value and net funding")
    points = [p for series in segments for p in series]
    days = [p[0] for p in points]
    first, last = days[0], days[-1]

    def draw(widget, cr):
        draw_chart(cr, segments, widget.get_allocated_width(), widget.get_allocated_height(), rates)

    def tooltip(widget, px, py, keyboard, tip):
        width = widget.get_allocated_width() - 139
        if width < 1:
            return False
        target = (px-93) / width * (last-first).days
        point = min(points, key=lambda p: abs((p[0]-first).days-target))
        caption = (f"1-year XIRR  {point[1]:.2f}%" if rates else
                   f"Portfolio  ${point[1]:,.2f}\nNet funding  ${point[2]:,.2f}")
        tip.set_text(f"{point[0]}\n{caption}")
        return True

    area.connect("draw", draw)
    area.set_has_tooltip(True)
    area.connect("query-tooltip", tooltip)
    return area


def growth_chart(rows, sun):
    composition = Composition(rows, sun)
    try:
        gi.require_foreign("cairo")
    except ImportError:
        fallback = label(composition.describe(), "muted")
        fallback.set_line_wrap(True)
        return fallback
    area = Gtk.DrawingArea(hexpand=True, vexpand=True)
    area.set_size_request(380, 156)
    area.get_accessible().set_name("Growth composition in CAD")
    area.get_accessible().set_description(composition.describe())
    area.connect("draw", lambda widget, cr: draw_composition(
        cr, composition, widget.get_allocated_width(), widget.get_allocated_height()))
    note = label(composition.note, "muted")
    note.set_line_wrap(True)
    note.set_max_width_chars(90)
    note.set_margin_start(12)
    note.set_margin_top(8)
    return line(note, area, vertical=True, gap=4)


class PerformanceView(Gtk.Box):
    def __init__(self, batch, preview):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12, vexpand=True)
        self.batch, self.preview = batch, preview
        if not batch.portfolios:
            self.add(label("No performance data. Check the files and try again.", "subtitle"))
            return
        self.pick = Gtk.ComboBoxText()
        self.pick.get_accessible().set_name("Portfolio")
        for pf in batch.portfolios:
            self.pick.append_text(pf.name.removeprefix("Assets:Investments:").replace(":", "  /  "))
        self.asof = Gtk.ComboBoxText()
        self.asof.get_accessible().set_name("Performance as of")
        title = label("Performance", "title")
        title.set_hexpand(True)
        self.add(line(title, self.pick, label("As of", "field-title"), self.asof, gap=12))
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, vexpand=True)
        self.add(self.content)
        self.pick.connect("changed", self.change_account)
        self.asof.connect("changed", self.refresh)
        self.pick.set_active(0)

    def change_account(self, combo):
        self.portfolio = self.batch.portfolios[combo.get_active()]
        self.asof.remove_all()
        for p in reversed(self.portfolio.periods):
            self.asof.append_text(str(p.end))
        self.asof.set_active(0)

    def refresh(self, combo):
        index = self.asof.get_active()
        if index == -1:
            return
        old_tab = self.tabs.get_current_page() if hasattr(self, "tabs") else 0
        for child in self.content.get_children():
            child.destroy()
        pf = self.portfolio
        end = pf.periods[-1-index].end
        self.end = end
        rows = pf.returns[end]
        strip = style(Gtk.Box(homogeneous=True), "performance-strip")
        self.content.add(strip)
        for title, value, details in [
            ("Market value · CAD", f"${rows[0]['Closing']:,.2f}", "Closing statement value"),
            *((r["Period"] + " XIRR", rate(r), r["Start"] + " to " + r["Date"] + "\n" + r["Details"])
              for r in rows),
        ]:
            number = label(value, "performance-value")
            if value.startswith("-"):
                style(number, "negative")
            card = style(line(label(title, "muted"), number, vertical=True, gap=3), "performance-stat")
            card.set_tooltip_text(details.strip())
            strip.add(card)

        warnings = [r["Details"] for r in rows if r["Details"] and "Need coverage" not in r["Details"]]
        note = warnings[0] if warnings else (
            f"History starts {pf.periods[0].start}. All rates are annualized. A dash means more history is needed.")
        hint = label(note, "performance-note" if warnings else "muted")
        hint.set_line_wrap(True)
        hint.set_max_width_chars(95)
        self.content.add(hint)
        self.tabs = Gtk.Notebook(vexpand=True, scrollable=True)
        self.content.add(style(line(self.tabs), "panel"))

        def add(title, widget):
            self.tabs.append_page(widget, Gtk.Label(label=title))

        add("Value", chart(pf, end))
        add("Returns", chart(pf, end, True))
        add("Breakdown", self.breakdown(rows))
        add("Growth composition", growth_chart(rows, self.batch.performance == "sun"))
        data = [r for r in self.batch.checks if r.get("Portfolio") == pf.name and r.get("Date", "") <= str(end)]
        history = [r for r in data if r.get("Period") == "Statement"]
        activity = [r for r in data if r.get("Period") == "Activity"]
        review = [r for r in rows if r["Details"]]
        review += [r for r in history if r.get("Details")]
        review += [r for r in self.batch.checks if not r.get("Period")
                   and r.get("Portfolio", pf.name) == pf.name]
        add("Statements", self.preview(history, HISTORY, "No statements."))
        add("Activity", self.preview(activity, ACTIVITY, "No dated activity for this period."))
        add(f"Review ({len(review)})", self.preview(review, CHECKS, "No issues found."))
        self.content.show_all()
        self.tabs.set_current_page(old_tab)

    def breakdown(self, rows):
        columns = [("Measure", "CAD", 248)] + [(r["Period"], r["Period"], 143) for r in rows]
        data, message = breakdown_data(rows, self.batch.performance == "sun")
        note = label(message, "muted")
        note.set_margin_start(12)
        note.set_margin_top(8)
        return line(note, self.preview(data, columns, ""), vertical=True, gap=6)
