"""Shared chart drawing and display values for performance reports and the GTK dashboard."""

import math
from base64 import b64encode
from dataclasses import dataclass
from datetime import date
from html import escape
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile


METRICS = [
    ("Opening", "Opening value"), ("Personal", "Your contributions"), ("Employer", "Employer"),
    ("Grants", "Total grants"), ("Federal", "    Federal"), ("Quebec", "    Quebec"),
    ("Other grants", "    Other grants"), ("Transfers in", "Transfers in"),
    ("Other inflows", "Other inflows"), ("Withdrawals", "Withdrawals"),
    ("Growth", "Investment growth"), ("Reinvested", "    Reinvested income"),
    ("Other growth", "    Other growth"),
    ("Closing", "Closing value"), ("With grants %", "XIRR with grants as benefit"),
]
TEAL, BLUE, GRAY = (.025, .46, .41), (.31, .37, .69), (.32, .40, .47)


def rate(row):
    return f"{row['XIRR %']:,.2f}%" if "XIRR %" in row else "—"


def chart_data(portfolio, end, rates):
    """New segments after gaps. Funding restarts at each new opening balance."""
    segments = []
    prev = None
    for p in portfolio.periods:
        if p.end > end:
            break
        if prev and p.verifies_gap_after(prev):
            if not rates:
                # The next statement's opening values the end of the gap.
                # Verified zero cash movement keeps the funding line level.
                segments[-1].append((p.start, float(p.opening), float(base)))
        elif not prev or prev.end != p.start or prev.closing != p.opening:
            base = p.opening
            segments.append([] if rates else [(p.start, float(base), float(base))])
        base += p.net_added
        if rates:
            value = portfolio.returns[p.end][0].get("XIRR %")
            if value is None:
                if segments[-1]:
                    segments.append([])
            else:
                segments[-1].append((p.end, float(value)))
        else:
            segments[-1].append((p.end, float(p.closing), float(base)))
        prev = p
    return [s for s in segments if s]


def draw_chart(cr, segments, width, height, rates):
    points = [p for series in segments for p in series]
    days = [p[0] for p in points]
    first, last = days[0], days[-1]
    values = [v for p in points for v in p[1:]]
    lo, hi = min(0, min(values)), max(0, max(values))
    if hi == lo:
        hi = lo + 1

    left, right = 93, width - 46
    top, bottom = 42, height - 30
    if right <= left or bottom <= top:
        return
    cr.select_font_face("Sans")
    cr.set_font_size(12)

    def text(x, y, caption, color=GRAY, align=0):
        cr.set_source_rgb(*color)
        cr.move_to(x - align * cr.text_extents(caption)[2], y)
        cr.show_text(caption)

    def x(day):
        ratio = (day-first).days / (last-first).days if first != last else .5
        return left + ratio * (right-left)

    def y(value):
        return bottom - (value-lo) * (bottom-top) / (hi-lo)

    def legend(left, caption, color, dashed=False):
        cr.set_source_rgb(*color)
        cr.set_line_width(2.5)
        cr.set_dash([5, 3] if dashed else [])
        cr.move_to(left, 18)
        cr.line_to(left + 20, 18)
        cr.stroke()
        cr.set_dash([])
        text(left + 27, 22, caption, color)

    legend(18, "Rolling 1-year XIRR" if rates else "Portfolio value", TEAL)
    if not rates:
        legend(172, "Opening value + net deposits", BLUE, True)
    steps = 4 if bottom - top >= 105 else 2
    for i in range(steps+1):
        tick = lo + (hi-lo) * i / steps
        caption = f"{tick:,.1f}%" if rates else f"${tick:,.0f}"
        text(left-11, y(tick)+4, caption, align=1)
        cr.set_source_rgb(.88, .91, .93)
        cr.set_line_width(1)
        cr.move_to(left, y(tick))
        cr.line_to(right, y(tick))
        cr.stroke()
    previous_x = -100
    for d in days:
        if d == last or (x(d)-previous_x > 100 and x(last)-x(d) > 100):
            text(x(d), bottom+20, d.strftime("%b %Y"), align=.5)
            previous_x = x(d)
    for series in segments:
        for index in ((1,) if rates else (2, 1)):
            cr.set_source_rgb(*(TEAL if index == 1 else BLUE))
            cr.set_line_width(2.5 if index == 1 else 1.8)
            cr.set_dash([] if index == 1 else [5, 4])
            cr.move_to(x(series[0][0]), y(series[0][index]))
            for p in series[1:]:
                cr.line_to(x(p[0]), y(p[index]))
            cr.stroke()
            cr.set_dash([])
            for p in series:
                cr.arc(x(p[0]), y(p[index]), 3.6 if p == series[-1] else 2.2, 0, math.tau)
                cr.fill()


def breakdown_data(rows, sun):
    def format_value(row, key):
        if key not in row or "Opening" not in row:
            return "—"
        if key.endswith("%"):
            return f"{row[key]:.2f}%"
        return f"{row[key]:,.2f}"

    data = [{"Measure": "From close", **{r["Period"]: r["Start"] for r in rows}}]
    for key, title in METRICS:
        if (key not in ("Opening", "Closing", "Growth", "Personal")
                and not any(r.get(key) for r in rows)):
            continue
        data.append({"Measure": title, **{r["Period"]: format_value(r, key) for r in rows}})
    message = "Growth includes reinvested income."
    if any(r.get("Growth composition") == "Estimated" for r in rows):
        message += " The income split is estimated for periods with missing statements. See Review."
    if any("With grants %" in r for r in rows):
        message += " Grant benefit XIRR excludes grants from deposits."
    if sun:
        message = "Member contributions include voluntary amounts. The plan reports total growth."
    return data, message


@dataclass
class Table:
    title: str
    headings: tuple
    rows: list
    widths: tuple
    numeric_from: int
    note: str = ""


def amount(value):
    return "—" if value is None else f"{value:,.2f}"


class Composition:
    """Render a split only when the two amounts are known for the entire period."""

    headings = ("Period", "Share of growth", "Reinvested income", "Other growth", "Total growth")

    def __init__(self, horizons, sun):
        self.note = "Other growth is total investment growth minus reinvested income. Losses are shown in CAD only."
        if sun:
            self.note = "Sun Life reports total growth without a separate reinvested income amount."
        elif any(r.get("Growth composition") == "Estimated" for r in horizons):
            self.note = "* Estimated split. Fund units and book costs suggest no reinvestments in the gap. See Review."
        self.rows = []
        for r in horizons:
            growth = r.get("Growth")
            share = r.get("Reinvested share %")
            if growth is None:
                bar = "See Review"
            elif "Other growth" not in r:
                bar = "Total only" if sun else "Incomplete activity"
            elif growth < 0:
                bar = "Net loss"
            elif growth == 0:
                bar = "No net growth"
            elif share is None:
                bar = "Offsetting loss"
            else:
                bar = share
            values = (r.get("Reinvested") if "Other growth" in r else None, r.get("Other growth"), growth)
            cells = tuple(amount(v) for v in values)
            percentages = (f"{share:.2f}%", f"{r['Other growth share %']:.2f}%") if share is not None else ("", "")
            suffix = " *" if r.get("Growth composition") == "Estimated" else ""
            self.rows.append((r["Period"] + suffix, bar, cells, percentages))

    def describe(self):
        lines = [self.note]
        for title, bar, cells, percentages in self.rows:
            parts = [title, *(f"{k} {v} {p}" for k, v, p in zip(self.headings[2:], cells, (*percentages, "")))]
            if isinstance(bar, str):
                parts.append(bar)
            lines.append(", ".join(parts))
        return "\n".join(lines)


def draw_composition(cr, composition, width, height):
    """Stacked shares and signed CAD amounts, shared by GTK and PDF."""
    ink, loss = (.09, .22, .28), (.68, .24, .15)
    cr.save()
    scale = min(width / 750, height / 205, 1.2)
    cr.scale(scale, scale)
    w, h = width / scale, min(height / scale, 265)
    top = (height / scale - h) / 2
    cr.translate(0, top)
    cr.select_font_face("Sans")

    def text(x, y, caption, color=ink, size=13, right=False):
        cr.set_source_rgb(*color)
        cr.set_font_size(size)
        cr.move_to(x - (cr.text_extents(caption)[2] if right else 0), y)
        cr.show_text(caption)

    def box(x, y, length, thickness, color):
        cr.set_source_rgb(*color)
        cr.rectangle(x, y, length, thickness)
        cr.fill()

    left, length = 105, w - 546
    ends = (w-299, w-152, w-13)
    text(13, 18, "Period", GRAY, 12)
    text(left, 18, "Share of growth", GRAY, 12)
    for x, heading, color in zip(ends, composition.headings[2:], (TEAL, BLUE, GRAY)):
        text(x, 18, heading, color, 12, True)
    step = (h - 28) / len(composition.rows)
    for i, (title, bar, cells, percentages) in enumerate(composition.rows):
        y = 28 + step * (i + .5)
        box(0, y - step / 2, w, 1, (.87, .91, .92))
        text(13, y+4, title)
        if isinstance(bar, str):
            text(left, y+4, bar, GRAY, 12)
        else:
            split = length * float(bar) / 100
            box(left, y-7, split, 14, TEAL)
            box(left+split, y-7, length-split, 14, BLUE)
        for x, cell, pct, color in zip(ends, cells, (*percentages, ""), (TEAL, BLUE, ink)):
            text(x, y-2 if pct else y+4, cell, loss if cell.startswith("-") else ink, 13, True)
            if pct:
                text(x, y+13, pct, color, 11.5, True)
    cr.restore()


class Report:
    """One portfolio as of one statement close. Exclude paths and other portfolios."""

    def __init__(self, batch, portfolio, end):
        if not any(p is portfolio for p in batch.portfolios) or end not in portfolio.returns:
            raise ValueError("Choose a portfolio and a statement date from this batch.")
        self.name = portfolio.name.removeprefix("Assets:Investments:").replace(":", " / ")
        self.end = end
        self.start = portfolio.periods[0].start
        horizons = portfolio.returns[end]
        self.cards = [("Market value · CAD", f"${horizons[0]['Closing']:,.2f}"),
                      *((r["Period"] + " XIRR", rate(r)) for r in horizons)]
        self.value = chart_data(portfolio, end, False)
        self.returns = chart_data(portfolio, end, True)
        self.composition = Composition(horizons, batch.performance == "sun")
        figures, note = breakdown_data(horizons, batch.performance == "sun")
        periods = tuple(r["Period"] for r in horizons)
        self.breakdown = Table("Breakdown", ("CAD", *periods),
                               [(r["Measure"], *(r[h] for h in periods)) for r in figures],
                               (32, 17, 17, 17, 17), 1, note)
        data = [r for r in batch.checks if r.get("Portfolio") == portfolio.name
                and r.get("Date", "") <= str(end)]
        history = [r for r in data if r.get("Period") == "Statement"]
        events = [r for r in data if r.get("Period") == "Activity"]
        # Show only applicable categories, keeping the closing balance and growth visible.
        keys = ["Opening", "Personal", "Employer", "Grants", "Transfers in", "Other inflows",
                "Withdrawals", "Reinvested", "Growth", "Closing"]
        cols = [k for k in keys if k in ("Opening", "Growth", "Closing") or any(r.get(k) for r in history)]
        self.history = Table("Statements", ("Through", *cols, "1 yr XIRR"),
                             [(r["Date"], *(amount(r.get(k)) for k in cols),
                               rate(portfolio.returns[date.fromisoformat(r["Date"])][0]))
                              for r in history],
                             (1.15, *([1] * len(cols)), .9), 1)
        self.activity = Table("Activity", ("Date", "Category", "Activity", "Amount", "XIRR cash flow"),
                              [(r["Date"], r["Category"], r["Activity"], amount(r["Amount"]),
                                amount(r["Cash flow"])) for r in events], (15, 20, 32, 15, 18), 3,
                              "Deposits are negative cash flows. Withdrawals are positive. "
                              "Reinvested income stays in the portfolio.")
        review = []
        if batch.errors:
            review.append(("Files", "Excluded", "Some files failed in this batch. "
                           "Check the app for details before relying on these results."))
        for r in horizons + history:
            if r.get("Details"):
                label = r["Date"] if r["Period"] == "Statement" else r["Period"]
                review.append((label, r["Status"], r["Details"]))
        self.review = Table("Review", ("Period", "Status", "Details"), review, (17, 17, 66), 3)
        self.notice = ""
        if review:
            self.notice = "See Review for coverage and checks."
            if batch.errors:
                self.notice = "Some files failed. " + self.notice
        count = f"{len(history)} statements" if len(history) != 1 else "1 statement"
        self.caption = f"{self.start} to {end}   ·   {count}   ·   CAD"
        self.explanation = "XIRR is annualized using actual days and a 365-day year. A dash means data is unavailable."


def html_report(report, cairo):
    """Single-file offline report. Charts contain only locally drawn paths."""
    def composition(data):
        headings = "".join(f'<th>{heading}</th>' for heading in data.headings)
        rows = []
        for title, bar, cells, percentages in data.rows:
            graphic = (escape(bar) if isinstance(bar, str) else
                       f'<div class="mix" aria-hidden="true"><div style="width:{bar:.2f}%"></div></div>')
            values = "".join(f'<td class="num">{escape(value)}<small>{pct}</small></td>'
                             for value, pct in zip(cells, (*percentages, "")))
            rows.append(f'<tr><td>{escape(title)}</td><td>{graphic}</td>{values}</tr>')
        return (f'<section id="composition"><h2>Growth composition</h2><p>{escape(data.note)}</p>'
                f'<div class="scroll"><table><thead><tr>{headings}</tr></thead>'
                f'<tbody>{"".join(rows)}</tbody></table></div></section>')

    def chart(segments, rates=False):
        title = "Rolling one-year returns" if rates else "Portfolio value"
        if not segments:
            return f"<h2>{title}</h2><p>No complete year with dated cash flows.</p>"
        data = BytesIO()
        surface = cairo.SVGSurface(data, 860, 235)
        draw_chart(cairo.Context(surface), segments, 860, 235, rates)
        surface.finish()
        encoded = b64encode(data.getvalue()).decode("ascii")
        return (f'<figure><h2>{title}</h2><img alt="{title}. See the statements table for values." '
                f'src="data:image/svg+xml;base64,{encoded}"></figure>')

    def table(t):
        def cell(tag, i, val):
            cls = "num" if i >= t.numeric_from else "sub" if val.startswith("    ") else ""
            return f'<{tag} class="{cls}">{escape(val)}</{tag}>'
        head = "".join(cell("th", i, v) for i, v in enumerate(t.headings))
        body = "".join("<tr>" + "".join(cell("td", i, v) for i, v in enumerate(row)) + "</tr>"
                       for row in t.rows)
        return (f'<section id="{t.title}"><h2>{t.title}</h2><div class="scroll">'
                f'<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'
                f'<p>{escape(t.note)}</p></section>')

    style = Path(__file__).with_name("assets").joinpath("performance.css").read_text(encoding="utf-8")
    name = escape(report.name)
    cards = "".join(f'<div>{escape(k)}<strong class="{"loss" if v.startswith("-") else ""}">'
                    f'{escape(v)}</strong></div>' for k, v in report.cards)
    notice = f'<a href="#Review">{report.notice}</a>' if report.notice else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{name} · Performance · {report.end}</title><style>{style}</style></head>
<body><main><header><b>Statement Extractor</b><span>Investment performance</span></header>
<h1>{name}</h1><p>{report.caption}</p>
<div class="cards">{cards}</div><p>{report.explanation} {notice}</p>
{chart(report.value)}{table(report.breakdown)}{composition(report.composition)}{chart(report.returns, True)}
{table(report.history)}{table(report.review) if report.review.rows else ""}
{table(report.activity) if report.activity.rows else '<h2>Activity</h2><p>No dated activity in this period.</p>'}
<footer>Statement Extractor · {name} · {report.end}</footer></main></body></html>"""


def save_visual(batch, path, portfolio=None, end=None):
    if portfolio is None:
        if len(batch.portfolios) != 1:
            raise ValueError("Select one portfolio for PDF or HTML. Use CSV to export the entire batch.")
        portfolio = batch.portfolios[0]
    report = Report(batch, portfolio, end or portfolio.periods[-1].end)
    try:
        import cairo
        if path.suffix.lower() == ".pdf":
            if __package__:
                from .performance_pdf import write_pdf
            else:
                from performance_pdf import write_pdf
    except (ImportError, ValueError) as exc:
        raise ValueError("Visual reports require Cairo and Pango. See the desktop setup instructions.") from exc
    path.parent.mkdir(parents=True, exist_ok=True)
    file = NamedTemporaryFile(mode="wb", dir=path.parent, delete=False)
    temp = Path(file.name)
    try:
        with file:
            if path.suffix.lower() == ".pdf":
                write_pdf(report, file)
            else:
                file.write(html_report(report, cairo).encode("utf-8"))
        temp.replace(path)
    except cairo.Error as error:
        raise ValueError(f"Could not draw the report. {error}") from error
    finally:
        temp.unlink(missing_ok=True)
