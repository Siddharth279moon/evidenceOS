from __future__ import annotations

import json
import tempfile
import zipfile
from pathlib import Path

from docx import Document
from PIL import Image, ImageDraw
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen.canvas import Canvas

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "tests" / "fixtures" / "p05"


def normalize_docx(path: Path) -> None:
    with zipfile.ZipFile(path) as source:
        members = [(item.filename, source.read(item)) for item in source.infolist()]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as target:
        for name, content in sorted(members):
            info = zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            target.writestr(info, content)


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    text_pdf = OUTPUT / "native-text-table.pdf"
    canvas = Canvas(str(text_pdf), pagesize=letter, invariant=1)
    canvas.drawString(72, 740, "EvidenceOS native specification")
    canvas.drawString(72, 720, "Maximum pressure is 42 bar and tolerance is 2 percent.")
    for y in (680, 660, 640):
        canvas.line(72, y, 300, y)
    for x in (72, 180, 300):
        canvas.line(x, 640, x, 680)
    canvas.drawString(80, 665, "Parameter")
    canvas.drawString(190, 665, "Value")
    canvas.drawString(80, 645, "Pressure")
    canvas.drawString(190, 645, "42 bar")
    canvas.save()

    image = Image.new("RGB", (1200, 1600), "white")
    draw = ImageDraw.Draw(image)
    draw.text(
        (80, 200),
        "SCANNED EVIDENCE\nPRESSURE 42 BAR",
        fill="black",
        stroke_width=1,
        font_size=72,
        spacing=30,
    )
    with tempfile.TemporaryDirectory() as directory:
        png = Path(directory) / "scan.png"
        image.save(png)
        canvas = Canvas(str(OUTPUT / "scanned.pdf"), pagesize=letter, invariant=1)
        canvas.drawImage(str(png), 0, 0, width=letter[0], height=letter[1])
        canvas.save()

    document = Document()
    document.core_properties.created = document.core_properties.modified
    document.add_heading("System requirements", level=1)
    document.add_paragraph("The system shall preserve evidence provenance.")
    document.add_paragraph("First bounded item", style="List Bullet")
    document.add_paragraph("Second bounded item", style="List Bullet")
    table = document.add_table(rows=3, cols=2)
    table.cell(0, 0).text = "Parameter"
    table.cell(0, 1).text = "Value"
    table.cell(1, 0).text = "Pressure"
    table.cell(1, 1).text = "42 bar"
    merged = table.cell(2, 0).merge(table.cell(2, 1))
    merged.text = "Merged evidence note"
    docx_path = OUTPUT / "lists-and-table.docx"
    document.save(str(docx_path))
    normalize_docx(docx_path)

    writer = PdfWriter()
    for page in PdfReader(text_pdf).pages:
        writer.add_page(page)
    writer.encrypt("fixture-password")
    with (OUTPUT / "encrypted.pdf").open("wb") as stream:
        writer.write(stream)
    (OUTPUT / "malformed.pdf").write_bytes(b"%PDF-1.7\nmalformed")
    expected = {
        "native-text-table.pdf": {"pages": 1, "contains": "42 bar", "tables_min": 1},
        "scanned.pdf": {"pages": 1, "ocr_pages": 1, "contains": "PRESSURE"},
        "lists-and-table.docx": {"tables": 1, "list_items": 2, "contains": "provenance"},
    }
    (OUTPUT / "expected.json").write_text(json.dumps(expected, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
