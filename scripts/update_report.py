"""Compila una nuova copia del template Pegaso con testo, codice e figure verificabili."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import zipfile

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from docx.table import _Cell


# Verifica che le immagini delle intestazioni ufficiali restino identiche nella nuova copia.
def media_hashes(path):
    with zipfile.ZipFile(path) as archive:
        return {
            name: hashlib.sha256(archive.read(name)).hexdigest()
            for name in archive.namelist()
            if name.startswith("word/media/")
        }


# Imposta una formattazione leggibile soltanto nel contenuto compilato, senza ridisegnare il template.
def text_paragraph(cell, text, kind="p"):
    paragraph = cell.add_paragraph()
    fmt = paragraph.paragraph_format
    fmt.space_before = Pt(5 if kind == "h" else 0)
    fmt.space_after = Pt(4)
    fmt.line_spacing = 1.0
    fmt.widow_control = True
    fmt.keep_with_next = kind == "h"
    paragraph.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY if kind == "p" else WD_ALIGN_PARAGRAPH.LEFT
    run = paragraph.add_run(text)
    run.font.name = "Consolas" if kind == "code" else "Times New Roman"
    run.font.size = Pt(8.5 if kind == "code" else 11)
    run.font.color.rgb = RGBColor(0, 0, 0)
    run.bold = kind == "h"
    if kind == "code":
        shade = OxmlElement("w:shd")
        shade.set(qn("w:fill"), "F0F2F5")
        paragraph._p.get_or_add_pPr().append(shade)
    return paragraph


# Sostituisce solo i segnaposto delle celle di testo; le figure provengono da file già esistenti.
def fill_cell(cell, blocks, project):
    for paragraph in list(cell.paragraphs):
        cell._tc.remove(paragraph._p)
    for block in blocks:
        kind = block["type"]
        if kind in {"p", "h", "code"}:
            text_paragraph(cell, block["text"], kind)
        elif kind == "image":
            path = (project / block["path"]).resolve()
            if not path.is_relative_to(project.resolve()) or not path.is_file():
                raise ValueError("Figura assente o esterna al progetto")
            paragraph = cell.add_paragraph()
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            paragraph.paragraph_format.keep_with_next = True
            paragraph.paragraph_format.space_before = Pt(4)
            shape = paragraph.add_run().add_picture(str(path), width=Inches(block.get("width", 6.25)))
            if shape.height > Inches(5.8):
                ratio = Inches(5.8) / shape.height
                shape.width = int(shape.width * ratio)
                shape.height = Inches(5.8)
            caption = text_paragraph(cell, block["caption"])
            caption.alignment = WD_ALIGN_PARAGRAPH.CENTER
            for run in caption.runs:
                run.font.size = Pt(9)
                run.italic = True
        else:
            raise ValueError("Tipo di contenuto sconosciuto: " + kind)


# Salva sempre un file nuovo e controlla struttura, campi compilati e integrità dell'originale.
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--content", type=Path, required=True)
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--author", required=True)
    args = parser.parse_args()
    if args.output.exists() or args.input.resolve() == args.output.resolve():
        raise SystemExit("Scegliere un nuovo file, senza sovrascrivere un documento precedente.")
    before = hashlib.sha256(args.input.read_bytes()).hexdigest()
    document = Document(args.input)
    nodes = list(document.element.body.iter(qn("w:tc")))
    if len(nodes) != 39:
        raise SystemExit("Il template ha una struttura diversa da quella verificata.")
    cells = [_Cell(node, document.tables[0]) for node in nodes]
    content = json.loads(args.content.read_text())["cells"]
    allowed = {8, 10, 12, 14, 16, 18, 20, 23, 25, 27, 30, 32, 34, 36, 38}
    untouched = {i: c._tc.xml for i, c in enumerate(cells) if i not in allowed}
    for index, blocks in content.items():
        number = int(index)
        if number not in allowed:
            raise SystemExit("Modifica non ammessa alle intestazioni del template")
        fill_cell(cells[number], blocks, args.project)
    document.core_properties.author = args.author
    document.core_properties.last_modified_by = args.author
    document.core_properties.title = "V.E.N.A. — Project Work L-31, traccia PW 26"
    document.core_properties.subject = "Server MCP e harness agentico per una PMI commerciale"
    document.save(args.output)
    actual = Document(args.output)
    result_cells = [_Cell(node, actual.tables[0]) for node in actual.element.body.iter(qn("w:tc"))]
    assert len(result_cells) == 39
    assert all(result_cells[i]._tc.xml == xml for i, xml in untouched.items())
    assert hashlib.sha256(args.input.read_bytes()).hexdigest() == before
    media = media_hashes(args.output)
    assert all(media.get(name) == value for name, value in media_hashes(args.input).items())
    assert result_cells[8].text == content["8"][0]["text"]
    assert result_cells[10].text == content["10"][0]["text"]
    assert not any("Inserisci qui il testo" in c.text for c in result_cells)
    words = sum(len(re.findall(r"\b[\w’'-]+\b", c.text)) for c in result_cells)
    summary = {
        "output": str(args.output),
        "words_including_captions": words,
        "body_prose_words": sum(
            len(b.get("text", "").split())
            for i, rows in content.items()
            if int(i) >= 23
            for b in rows
            if b["type"] in {"p", "h"}
        ),
        "figures_added": sum(b["type"] == "image" for rows in content.values() for b in rows),
        "original_unchanged": True,
        "template_structure_preserved": True,
        "personal_fields_match_supplied_values": True,
    }
    args.output.with_suffix(".verification.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2)
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
