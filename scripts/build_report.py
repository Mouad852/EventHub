"""Render the editable EventHub report draft to a local PDF using ReportLab."""
from html import escape
import json
from pathlib import Path

from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Table, TableStyle


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "docs" / "final-report-draft.md"
OUTPUT = ROOT / "output" / "pdf" / "EventHub-report-draft.pdf"


def configure_fonts():
    windows_fonts = Path("C:/Windows/Fonts")
    if (windows_fonts / "arial.ttf").exists() and (windows_fonts / "arialbd.ttf").exists():
        pdfmetrics.registerFont(TTFont("ReportBody", str(windows_fonts / "arial.ttf")))
        pdfmetrics.registerFont(TTFont("ReportBold", str(windows_fonts / "arialbd.ttf")))
        return "ReportBody", "ReportBold"
    return "Helvetica", "Helvetica-Bold"


def architecture_diagram():
    drawing = Drawing(490, 206)
    ink = colors.HexColor("#24364B")
    light = colors.HexColor("#EAF1F8")

    def box(x, y, w, h, label, fill=light):
        drawing.add(Rect(x, y, w, h, rx=5, ry=5, fillColor=fill, strokeColor=ink, strokeWidth=0.7))
        drawing.add(String(x + w / 2, y + h / 2 - 3, label, textAnchor="middle", fontName="Helvetica", fontSize=8, fillColor=ink))

    def arrow(x1, y1, x2, y2):
        drawing.add(Line(x1, y1, x2, y2, strokeColor=ink, strokeWidth=0.8))
        if y2 < y1:
            drawing.add(Polygon([x2-3, y2+5, x2+3, y2+5, x2, y2], fillColor=ink, strokeColor=ink))

    box(180, 177, 130, 22, "Attendee / organizer / admin", colors.white)
    box(180, 142, 130, 22, "Web application + gateway")
    arrow(245, 177, 245, 164)
    widths = [70, 70, 70, 70, 70, 70]
    labels = ["Identity", "Availability", "Orders + saga", "Payments", "Tickets", "Notifications"]
    xs = [10, 90, 170, 250, 330, 410]
    for x, width, label in zip(xs, widths, labels):
        box(x, 91, width, 25, label)
        drawing.add(Line(x + width/2, 116, x + width/2, 132, strokeColor=ink, strokeWidth=0.6))
    drawing.add(Line(45, 132, 445, 132, strokeColor=ink, strokeWidth=0.6))
    arrow(245, 142, 245, 132)
    box(10, 45, 220, 24, "Owned databases + transactional outboxes", colors.white)
    box(260, 45, 220, 24, "RabbitMQ -> dashboard / function", colors.white)
    box(115, 6, 260, 22, "Optional S3, SNS, Lambda and DynamoDB", colors.white)
    drawing.add(Line(120, 91, 120, 69, strokeColor=ink, strokeWidth=0.6))
    drawing.add(Line(370, 91, 370, 69, strokeColor=ink, strokeWidth=0.6))
    return drawing


def sequence_diagram():
    drawing = Drawing(490, 175)
    ink = colors.HexColor("#24364B")
    positions = [38, 138, 238, 338, 445]
    labels = ["Attendee", "Order / saga", "Availability", "Payment", "Tickets"]
    for x, label in zip(positions, labels):
        drawing.add(Rect(x - 34, 150, 68, 20, rx=4, ry=4,
                         fillColor=colors.HexColor("#EAF1F8"), strokeColor=ink, strokeWidth=0.7))
        drawing.add(String(x, 156, label, textAnchor="middle", fontName="Helvetica", fontSize=7.5, fillColor=ink))
        drawing.add(Line(x, 148, x, 7, strokeColor=colors.HexColor("#A7B7C6"), strokeWidth=0.6))

    def step(source, target, y, label):
        start, end = positions[source], positions[target]
        direction = 1 if end > start else -1
        drawing.add(Line(start, y, end, y, strokeColor=ink, strokeWidth=0.8))
        drawing.add(Polygon([end, y, end - direction*5, y + 3, end - direction*5, y - 3], fillColor=ink, strokeColor=ink))
        drawing.add(String((start + end) / 2, y + 3, label, textAnchor="middle", fontName="Helvetica", fontSize=7, fillColor=ink))

    step(0, 1, 132, "Create order")
    step(1, 2, 109, "Hold and begin payment")
    step(1, 3, 86, "Charge or reconcile")
    step(1, 2, 63, "Commit allocation")
    step(1, 4, 40, "Verify and issue")
    step(1, 0, 17, "Confirm order")
    return drawing


def hexagonal_diagram():
    """Show the order saga's code dependencies on the application and its ports."""
    drawing = Drawing(490, 220)
    ink, light = colors.HexColor("#24364B"), colors.HexColor("#EAF1F8")

    def box(x, y, w, h, label, fill=light):
        drawing.add(Rect(x, y, w, h, rx=4, ry=4, fillColor=fill, strokeColor=ink, strokeWidth=.7))
        drawing.add(String(x+w/2, y+h/2-3, label, textAnchor="middle", fontName="Helvetica", fontSize=7.5, fillColor=ink))

    def arrow(x1, y1, x2, y2):
        drawing.add(Line(x1, y1, x2, y2, strokeColor=ink, strokeWidth=.8))
        if x2 > x1:
            points = [x2, y2, x2-5, y2+3, x2-5, y2-3]
        elif y2 > y1:
            points = [x2, y2, x2-3, y2-5, x2+3, y2-5]
        else:
            points = [x2, y2, x2-3, y2+5, x2+3, y2+5]
        drawing.add(Polygon(points, fillColor=ink, strokeColor=ink))

    box(5, 171, 110, 28, "Worker entry point", colors.white)
    box(175, 171, 140, 28, "Saga application workflow")
    box(375, 171, 110, 28, "Order domain rules", colors.white)
    arrow(115, 185, 175, 185)
    arrow(315, 185, 375, 185)
    ports = [(70, "SagaStore"), (195, "BookingServices"), (320, "StageTracing")]
    adapters = [(70, "PostgreSQL adapter"), (195, "HTTP adapter"), (320, "Tracing adapter")]
    for x, label in ports:
        box(x, 103, 100, 24, label, colors.white)
    for x, label in adapters:
        box(x, 45, 100, 24, label)
        arrow(x+50, 69, x+50, 103)
    drawing.add(Line(245, 171, 245, 155, strokeColor=ink, strokeWidth=.8))
    drawing.add(Line(120, 155, 370, 155, strokeColor=ink, strokeWidth=.8))
    for x, _ in ports:
        arrow(x+50, 155, x+50, 127)
    drawing.add(String(245, 16, "Arrows show code dependencies; adapters implement the ports.", textAnchor="middle", fontName="Helvetica", fontSize=7.5, fillColor=ink))
    return drawing


def trace_diagram(data):
    """Render selected measured spans relative to the start of the trace."""
    rows = data["rows"]
    drawing = Drawing(490, 220)
    ink, accent = colors.HexColor("#24364B"), colors.HexColor("#3975A3")
    left, width = 190, 230
    maximum = max(row["start_ms"] + row["duration_ms"] for row in rows) * 1.05
    for index, row in enumerate(rows):
        y = 192 - index * 17
        drawing.add(String(2, y, f'{row["service"]}: {row["operation"]}', fontName="Helvetica", fontSize=8, fillColor=ink))
        drawing.add(Line(left, y + 2, left + width, y + 2, strokeColor=colors.HexColor("#DEE5EB"), strokeWidth=.5))
        x = left + width * row["start_ms"] / maximum
        bar = max(1.5, width * row["duration_ms"] / maximum)
        drawing.add(Rect(x, y - 1, bar, 6, fillColor=accent, strokeColor=None))
        drawing.add(String(425, y, f'{row["start_ms"]:.0f} ms', fontName="Helvetica", fontSize=7, fillColor=ink))
    drawing.add(String(left, 12, "0 ms", fontName="Helvetica", fontSize=7, fillColor=ink))
    drawing.add(String(left + width, 12, f"{maximum:.0f} ms", textAnchor="end", fontName="Helvetica", fontSize=7, fillColor=ink))
    drawing.add(String(425, 207, "Start offset", fontName="Helvetica", fontSize=7, fillColor=ink))
    return drawing


def render():
    regular, bold = configure_fonts()
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="ReportTitle", fontName=bold, fontSize=20, leading=25,
                              textColor=colors.HexColor("#17365D"), spaceAfter=13))
    styles.add(ParagraphStyle(name="ReportHeading", fontName=bold, fontSize=14, leading=18,
                              textColor=colors.HexColor("#17365D"), spaceBefore=12, spaceAfter=7,
                              keepWithNext=True))
    styles.add(ParagraphStyle(name="ReportSubheading", fontName=bold, fontSize=10.5, leading=14,
                              textColor=colors.HexColor("#2C5679"), spaceBefore=8, spaceAfter=5,
                              keepWithNext=True))
    styles.add(ParagraphStyle(name="ReportBody", fontName=regular, fontSize=9.4, leading=13.5,
                              spaceAfter=7, splitLongWords=True))
    styles.add(ParagraphStyle(name="ReportBullet", parent=styles["ReportBody"], leftIndent=12,
                              firstLineIndent=-8, spaceAfter=4))
    styles.add(ParagraphStyle(name="ReportCaption", fontName=regular, fontSize=8, leading=10,
                              alignment=TA_CENTER, textColor=colors.HexColor("#4E6070"), spaceAfter=8))
    styles.add(ParagraphStyle(name="ReportCell", fontName=regular, fontSize=8, leading=10.5,
                              splitLongWords=True))
    styles.add(ParagraphStyle(name="ReportCellHeader", fontName=bold, fontSize=8, leading=10.5,
                              textColor=colors.white, splitLongWords=True))
    story = []
    paragraph = []
    table_rows = []

    def flush():
        if paragraph:
            story.append(Paragraph(escape(" ".join(paragraph)), styles["ReportBody"]))
            paragraph.clear()

    def flush_table():
        if not table_rows:
            return
        columns = len(table_rows[0])
        widths = [100, 190, 191] if columns == 3 else [135, 346]
        rows = [[Paragraph(escape(cell), styles["ReportCellHeader"] if i == 0 else styles["ReportCell"])
                 for cell in row] for i, row in enumerate(table_rows)]
        table = Table(rows, colWidths=widths, repeatRows=1, hAlign="LEFT")
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#284B6A")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F2F6FA")]),
            ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#BBC8D2")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(table)
        table_rows.clear()

    for raw in SOURCE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("|") and line.endswith("|"):
            flush()
            cells = [cell.strip() for cell in line[1:-1].split("|")]
            if not all(cell and set(cell) <= {"-", ":"} for cell in cells):
                table_rows.append(cells)
            continue
        flush_table()
        if not line:
            flush()
        elif line in {"[[architecture]]", "[[sequence]]", "[[hexagonal]]", "[[trace]]"}:
            flush()
            if line == "[[architecture]]":
                diagram, caption = architecture_diagram(), "Figure 1. Local service boundaries and optional managed services"
            elif line == "[[sequence]]":
                diagram, caption = sequence_diagram(), "Figure 2. Booking interactions across service boundaries"
            elif line == "[[hexagonal]]":
                diagram, caption = hexagonal_diagram(), "Figure 3. Order saga application ports and adapters"
            else:
                data = json.loads((ROOT / "docs/report-figures/booking-trace.json").read_text(encoding="utf-8"))
                diagram, caption = trace_diagram(data), "Figure 4. Selected spans from one synthetic local booking trace"
            heading = story.pop() if story and isinstance(story[-1], Paragraph) and story[-1].style.name == "ReportSubheading" else None
            story.append(KeepTogether(([heading] if heading else []) + [diagram, Paragraph(caption, styles["ReportCaption"])]))
        elif line.startswith("### "):
            flush()
            story.append(Paragraph(escape(line[4:]), styles["ReportSubheading"]))
        elif line.startswith("## "):
            flush()
            story.append(Paragraph(escape(line[3:]), styles["ReportHeading"]))
        elif line.startswith("# "):
            flush()
            story.append(Paragraph(escape(line[2:]), styles["ReportTitle"]))
        elif line.startswith("- "):
            flush()
            story.append(Paragraph("&#8226; " + escape(line[2:]), styles["ReportBullet"]))
        elif len(line) > 2 and line[0].isdigit() and ". " in line[:4]:
            flush()
            story.append(Paragraph(escape(line), styles["ReportBullet"]))
        else:
            paragraph.append(line)
    flush()
    flush_table()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(OUTPUT), pagesize=A4, rightMargin=20*mm, leftMargin=20*mm,
                            topMargin=19*mm, bottomMargin=18*mm, title="EventHub - Working Report")

    def page(canvas, document):
        canvas.saveState()
        canvas.setFont(regular, 8)
        canvas.setFillColor(colors.HexColor("#596A79"))
        canvas.drawString(20*mm, 10*mm, "EventHub | Working draft - final verification required")
        canvas.drawRightString(A4[0]-20*mm, 10*mm, str(document.page))
        canvas.restoreState()

    doc.build(story, onFirstPage=page, onLaterPages=page)
    print(f"Wrote {OUTPUT}")


if __name__ == "__main__":
    render()
