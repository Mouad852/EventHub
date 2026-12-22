"""Build an editable INPT-template report from the verified EventHub draft."""
from pathlib import Path
import json
import re
import shutil

from reportlab.graphics import renderPDF
from build_report import architecture_diagram, hexagonal_diagram, sequence_diagram, trace_diagram

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "docs" / "report-template"
SHOTS = ROOT / "docs" / "report-figures"
OUT = ROOT / "output" / "report-inpt"

FIGURES = [
    ("event-form.png", "event-form.png", "The organizer enters the event details and ticket type."),
    ("pending.png", "pending.png", "The event is pending administrator approval."),
    ("approved.png", "approved.png", "The administrator view shows the approved event as published."),
    ("discovery.png", "discovery.png", "The published event appears in the discovery view."),
    ("booking.png", "booking.png", "An attendee can choose the ticket quantity and book; payment is simulated."),
    ("confirmation.png", "confirmation.png", "The in-app confirmation appears in the attendee's messages."),
    ("dashboard.png", "dashboard.png", "The organizer dashboard shows the sales projection at the time of capture."),
    ("check-in.png", "check-in.png", "A ticket is checked in successfully after the interface fix."),
]


def tex(value):
    substitutions = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_\allowbreak{}", "/": r"/\allowbreak{}", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}
    return "".join(substitutions.get(c, c) for c in value)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "figures").mkdir(exist_ok=True)
    cls = (TEMPLATE / "RapportINPTCLOUD.cls").read_text(encoding="utf-8")
    cls = cls.replace(r"\RequirePackage[french]{babel}", r"\RequirePackage[english]{babel}")
    cls = cls.replace("Insitut National des Postes et Telecommunications", "Institut National des Postes et Telecommunications")
    cls = cls.replace("Realisé par :", "Prepared by:").replace("Encadrant :", "Supervisor:")
    cls = cls.replace("{\\large 5 Juillet 2026}", "{\\large \\today}")
    cls = re.sub(r"\s*~\s*\\begin\{minipage\}\{0\.4\\textwidth\}.*?\\end\{minipage\}", "", cls, flags=re.DOTALL)
    (OUT / "RapportINPTCLOUD.cls").write_text(cls, encoding="utf-8")
    for name in ("Logo_inpt.PNG", "blue clouds.jpg"):
        shutil.copy2(TEMPLATE / name, OUT / name)
    for source, destination, _ in FIGURES:
        shutil.copy2(SHOTS / source, OUT / "figures" / destination)
    renderPDF.drawToFile(architecture_diagram(), str(OUT / "figures" / "architecture.pdf"))
    renderPDF.drawToFile(sequence_diagram(), str(OUT / "figures" / "booking-sequence.pdf"))
    renderPDF.drawToFile(hexagonal_diagram(), str(OUT / "figures" / "hexagonal.pdf"))
    trace_data = json.loads((SHOTS / "booking-trace.json").read_text(encoding="utf-8"))
    renderPDF.drawToFile(trace_diagram(trace_data), str(OUT / "figures" / "booking-trace.pdf"))

    result = [r"\documentclass{RapportINPTCLOUD}", r"\usepackage{longtable}", r"\usepackage{array}", r"\usepackage{booktabs}", r"\usepackage{ragged2e}", r"\begin{document}",
              r"\UE{Cloud Application Development}", r"\titre{EventHub}", r"\sujet{Final Project Report -- Working Draft}", r"\eleves{Mouad \textsc{Chaouni}}",
              r"\fairemarges", r"\rhead{\small\nouppercase{\leftmark}}", r"\lfoot{\footnotesize Cloud Application Development}", r"\cfoot{\footnotesize EventHub -- Working Draft}", r"\rfoot{\thepage}", r"\fairepagedegarde", r"\tabledematieres", r"\sloppy"]
    lines = (ROOT / "docs" / "final-report-draft.md").read_text(encoding="utf-8").splitlines()
    paragraph, table = [], []

    def flush():
        if paragraph:
            body = tex(" ".join(paragraph))
            result.append((r"{\RaggedRight " + body + r"\par}") if "docs/" in body or "scripts/" in body else body + "\n")
            paragraph.clear()

    def flush_table():
        if not table:
            return
        cols = len(table[0]); widths = [0.16, 0.35, 0.35] if cols == 3 else [0.24, 0.64]
        spec = "".join(r">{\RaggedRight\arraybackslash}p{" + str(w) + r"\linewidth}" for w in widths)
        result.extend([r"\small", r"\begin{longtable}{" + spec + "}", r"\toprule"])
        for index, row in enumerate(table):
            result.append(" & ".join((r"\textbf{" + tex(cell) + "}") if index == 0 else tex(cell) for cell in row) + r" \\")
            if index == 0:
                result.extend([r"\midrule", r"\endfirsthead", r"\toprule", " & ".join(r"\textbf{" + tex(cell) + "}" for cell in row) + r" \\", r"\midrule", r"\endhead"])
        result.extend([r"\bottomrule", r"\end{longtable}", r"\normalsize"])
        table.clear()

    for raw in lines:
        line = raw.strip()
        if line.startswith("|") and line.endswith("|"):
            flush()
            cells = [c.strip() for c in line[1:-1].split("|")]
            if not all(c and set(c) <= {"-", ":"} for c in cells): table.append(cells)
            continue
        flush_table()
        if not line:
            flush()
        elif line.startswith("# ") or line == "## Working report - verification and final review required":
            continue
        elif line in {"[[architecture]]", "[[sequence]]", "[[hexagonal]]", "[[trace]]"}:
            flush()
            figure, caption = {
                "[[architecture]]": ("architecture.pdf", "Local service boundaries and optional managed services."),
                "[[sequence]]": ("booking-sequence.pdf", "Booking interactions across service boundaries."),
                "[[hexagonal]]": ("hexagonal.pdf", "Order saga application ports and adapters; arrows show code dependencies."),
                "[[trace]]": ("booking-trace.pdf", "Selected spans from one synthetic local booking trace; other spans are omitted."),
            }[line]
            result.extend([r"\begin{figure}[htbp]", r"\centering", r"\includegraphics[width=\linewidth]{figures/" + figure + "}", r"\caption{" + caption + "}", r"\end{figure}"])
        elif line.startswith("### "):
            flush(); title = re.sub(r"^\d+\.\d+\s+", "", line[4:]); result.append(r"\subsection{" + tex(title) + "}")
        elif line.startswith("## "):
            flush(); title = re.sub(r"^\d+\.\s+", "", line[3:]); result.append(r"\section{" + tex(title) + "}")
        elif line.startswith("- "):
            flush(); result.append(r"{\RaggedRight\noindent\textbullet\ " + tex(line[2:]) + r"\par}")
        else:
            paragraph.append(line)
    flush(); flush_table()
    result.extend([r"\clearpage", r"\section{Local demonstration screenshots}",
        "The following screenshots were captured during the local demonstration on 19 December 2026. They illustrate the visible user journey; they do not establish production performance or real payment and email delivery. The dashboard is eventually consistent and its figures describe the moment shown."])
    for _, name, caption in FIGURES:
        result.extend([r"\begin{figure}[htbp]", r"\centering", r"\includegraphics[width=\linewidth,height=0.67\textheight,keepaspectratio]{figures/" + name + "}", r"\caption{" + tex(caption) + "}", r"\end{figure}", r"\FloatBarrier"])
    result.append(r"\end{document}")
    (OUT / "EventHub-report.tex").write_text("\n".join(result) + "\n", encoding="utf-8")
    print("Prepared editable report at", OUT)


if __name__ == "__main__": main()
