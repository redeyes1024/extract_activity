"""Printable performance reports, drawn with the desktop's Cairo and Pango bindings."""

import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
gi.require_foreign("cairo")
from gi.repository import Pango, PangoCairo

if __package__:
    from .performance_report import draw_chart, draw_composition
else:
    from performance_report import draw_chart, draw_composition


# US Letter, in points.
WIDTH, HEIGHT = 612, 792
LEFT, RIGHT, BOTTOM = 34, 578, 742
CONTENT = RIGHT - LEFT
INK, TEAL, MUTED = "183947", "076e62", "506875"
WHITE, LINE, PALE, STRIPE = "ffffff", "d9e5e7", "e9f5f2", "f2f7f8"
WARN, LOSS = "884a16", "aa402d"


class Document:
    def __init__(self, report, surface):
        self.report = report
        self.cr = cairo.Context(surface)
        self.page = 0

    def color(self, hex_color):
        self.cr.set_source_rgb(*(component / 255 for component in bytes.fromhex(hex_color)))

    def box(self, x, y, width, height, color):
        self.color(color)
        self.cr.rectangle(x, y, width, height)
        self.cr.fill()

    def text(self, value, x, y, width, size=9, color=INK, bold=False, right=False, measure=False):
        layout = PangoCairo.create_layout(self.cr)
        font = Pango.FontDescription.from_string("Sans Bold" if bold else "Sans")
        font.set_absolute_size(size * Pango.SCALE)
        layout.set_font_description(font)
        layout.set_width(round(width * Pango.SCALE))
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        if right:
            layout.set_alignment(Pango.Alignment.RIGHT)
        layout.set_text(value, -1)
        if not measure:
            self.color(color)
            self.cr.move_to(x, y)
            PangoCairo.show_layout(self.cr, layout)
        return layout.get_size()[1] / Pango.SCALE

    def new_page(self):
        if self.page:
            self.cr.show_page()
        self.page += 1
        for i, h in enumerate((6, 10, 14)):
            self.box(LEFT + 5*i, 36-h, 3.5, h, TEAL)
        self.text("Statement Extractor", LEFT+20, 21, 200, 10, TEAL, True)
        self.text("INVESTMENT PERFORMANCE     /     CAD", RIGHT-235, 23, 235, 8, MUTED, True, True)
        self.box(LEFT, 46, CONTENT, .65, LINE)
        self.box(LEFT, 754, CONTENT, .65, LINE)
        self.text(f"Statement close   {self.report.end}", LEFT, 760, 285, 8, MUTED)
        self.text(f"Page {self.page}", RIGHT-90, 760, 90, 8, MUTED, right=True)
        self.y = 55
        if self.page > 1:
            self.y += self.text(self.report.name, LEFT, self.y, CONTENT, 10, TEAL, True) + 10

    def intro(self):
        r = self.report
        self.y += self.text(r.name, LEFT, self.y, CONTENT, 21, INK, True) + 1
        self.y += self.text(r.caption, LEFT, self.y, CONTENT, 9, MUTED) + 13
        x = LEFT
        for (title, value), width in zip(r.cards, (144, 98, 98, 98, 106)):
            self.box(x, self.y, width-1, 52, PALE)
            self.text(title, x+9, self.y+7, width-16, 8, MUTED)
            size = 15 if len(value) < 13 else 12
            self.text(value, x+9, self.y+21, width-16, size, LOSS if value.startswith("-") else TEAL, True)
            x += width
        self.y += 58
        self.y += self.text(r.explanation, LEFT, self.y, CONTENT, 8, MUTED) + 4
        if r.notice:
            self.y += self.text(r.notice, LEFT, self.y, CONTENT, 8.5, WARN, True) + 4
        self.y += 10

    def chart(self, segments, rates=False):
        title = "Rolling one-year returns" if rates else "Portfolio value"
        self.y += self.text(title, LEFT, self.y, CONTENT, 13, INK, True) + 4
        if not segments:
            self.y += self.text("No complete year with dated cash flows.", LEFT, self.y, CONTENT, 9, MUTED) + 16
            return
        self.cr.save()
        self.cr.translate(LEFT, self.y)
        scale = CONTENT / 830
        self.cr.scale(scale, scale)
        draw_chart(self.cr, segments, 830, 244, rates)
        self.cr.restore()
        self.y += 244 * scale + 16

    def composition(self):
        if self.y + 186 > BOTTOM:
            self.new_page()
        self.y += self.text("Growth composition", LEFT, self.y, CONTENT, 13, INK, True) + 4
        self.y += self.text(self.report.composition.note, LEFT, self.y, CONTENT, 8.5, MUTED) + 4
        self.cr.save()
        self.cr.translate(LEFT, self.y)
        draw_composition(self.cr, self.report.composition, CONTENT, 138)
        self.cr.restore()
        self.y += 153

    def table(self, t):
        widths = [w * CONTENT / sum(t.widths) for w in t.widths]
        size = 8.5 if len(widths) <= 7 else 7.5
        review = t.title == "Review"

        def row(cells, y, header=False, stripe=False, measure=False):
            bold = header or (t is self.report.breakdown and cells[0] in ("Closing value", "Investment growth"))
            height = max(self.text(v, 0, 0, w-10, size, bold=bold, measure=True)
                         for v, w in zip(cells, widths)) + 7
            if measure:
                return height
            if header or stripe:
                self.box(LEFT, y, CONTENT, height, (WARN if review else INK) if header else STRIPE)
            x = LEFT
            for i, (val, width) in enumerate(zip(cells, widths)):
                loss = val.startswith("-") and t is not self.report.activity
                color = WHITE if header else LOSS if loss else INK
                self.text(val, x+5, y+3, width-10, size, color, bold, i >= t.numeric_from)
                x += width
            return height

        def heading(continued):
            title = t.title + ("  ·  continued" if continued else "")
            self.y += self.text(title, LEFT, self.y, CONTENT, 13, WARN if review else INK, True) + 6
            if t.note and not continued:
                self.y += self.text(t.note, LEFT, self.y, CONTENT, 8.5, MUTED) + 7
            self.y += row(t.headings, self.y, header=True)

        if not t.rows:
            return
        head_height = row(t.headings, 0, header=True, measure=True) + 27
        if t.note:
            head_height += self.text(t.note, 0, 0, CONTENT, 8.5, measure=True) + 7
        heights = [row(cells, 0, measure=True) for cells in t.rows]
        if self.y + head_height + sum(heights[:3]) > BOTTOM:
            self.new_page()
        heading(False)
        for i, (cells, height) in enumerate(zip(t.rows, heights)):
            if self.y + height > BOTTOM:
                self.new_page()
                heading(True)
            if self.y + height > BOTTOM:
                raise ValueError("A report row is too long for a PDF page. Save as HTML instead.")
            self.y += row(cells, self.y, stripe=i % 2 == 1)
        self.box(LEFT, self.y, CONTENT, .5, LINE)
        self.y += 17


def write_pdf(report, stream):
    surface = cairo.PDFSurface(stream, WIDTH, HEIGHT)
    surface.set_metadata(cairo.PDF_METADATA_TITLE, f"{report.name} · Performance · {report.end}")
    surface.set_metadata(cairo.PDF_METADATA_CREATOR, "Statement Extractor")
    doc = Document(report, surface)
    doc.new_page()
    doc.intro()
    doc.chart(report.value)
    doc.table(report.breakdown)
    doc.composition()
    doc.table(report.review)
    if doc.y + 300 > BOTTOM:
        doc.new_page()
    doc.chart(report.returns, True)
    doc.table(report.history)
    if report.activity.rows:
        doc.table(report.activity)
    else:
        if doc.y + 32 > BOTTOM:
            doc.new_page()
        doc.text("No dated activity in this period.", LEFT, doc.y, CONTENT, 9, MUTED)
    surface.finish()
