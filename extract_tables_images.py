#!/usr/bin/env python3
"""Pull the tables and pictures out of a PDF with Docling.

Used by the Streamlit app (app.py: with the dataset, or on their own) and from the command
line. For each PDF the command line writes, in page order:
  <out>/<name>/tables.md                     every table, as Markdown, numbered Table 1, Table 2 ...
  <out>/<name>/tables/table_1.md, ...        the same tables, one file each
      (--table-format excel: tables.xlsx instead, one sheet per table;
       --table-format csv: tables/table_1.csv, ... instead)
  <out>/<name>/images.zip                    image_1.png, image_2.png ... every picture/figure

Docling finds tables and pictures with a layout model that looks at the rendered page, so it
also works on PDFs like the Odia textbooks where every line of text is a small image and the
PDF has no text layer. The words inside tables are read with Tesseract (default: Odia + English):
Docling finds the table's rows and columns, then each table is read again at 300 dpi with its
lines painted out and each word is put into its cell (reread_tables).

Examples:
  python extract_tables_images.py book.pdf
  python extract_tables_images.py book.pdf -o out --lang ori,eng
  python extract_tables_images.py folder_of_pdfs --pages 1-5
  python extract_tables_images.py book.pdf --no-ocr     (PDF already has real text)
  python extract_tables_images.py book.pdf --only tables
  python extract_tables_images.py book.pdf --only tables --table-format excel
  python extract_tables_images.py book.pdf --only pictures     (fast: nothing is OCR'd)

Needs: python -m pip install -r requirements.txt   (and Tesseract with the language packs)
The first run downloads Docling's layout and table models from huggingface.co.
"""

import argparse
import csv
import hashlib
import io
import sys
import zipfile
from pathlib import Path


def available():
    """True when Docling is installed."""
    try:
        import docling  # noqa: F401
        return True
    except ImportError:
        return False


def build_converter(langs=("ori", "eng"), ocr=True, scale=2.0, tables=True, pictures=True):
    """tables / pictures: what find() will be asked for; the steps only the other one needs are
    skipped. Pictures alone need no OCR (and no Tesseract) and no table model, so they are much faster."""
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import (PdfPipelineOptions, TableFormerMode,
                                                    TesseractCliOcrOptions)
    from docling.document_converter import DocumentConverter, PdfFormatOption

    ocr = ocr and tables   # only the words inside tables are used
    opts = PdfPipelineOptions()
    opts.do_table_structure = tables
    opts.table_structure_options.mode = TableFormerMode.ACCURATE
    # True: each table cell gets the OCR words that fall inside it. False would read the cell text
    # from the PDF's own text layer, which scanned PDFs do not have, so every cell came out empty.
    opts.table_structure_options.do_cell_matching = True
    opts.generate_picture_images = pictures
    opts.images_scale = scale  # 2.0 = 144 dpi crops
    opts.do_ocr = ocr
    if ocr:
        opts.ocr_options = TesseractCliOcrOptions(lang=list(langs), force_full_page_ocr=True)
        # Docling only looks for "tesseract" on PATH; use the same program the app finds
        # (PATH, or C:\Program Files\Tesseract-OCR on Windows) so it works without PATH set up.
        from pdf_text import find_tesseract
        exe = find_tesseract()
        if exe:
            opts.ocr_options.tesseract_cmd = exe
        # Docling runs Tesseract's orientation check (OSD) on every page and rotates the page by
        # what it reports. OSD knows Latin-type scripts well but not Odia and other Indic scripts:
        # it often calls a straight Odia page "upside down" (180), the page is flipped and the OCR
        # (and so every table cell) comes out as nonsense. Scanned textbooks are upright, so skip it.
        from docling.models.stages.ocr import tesseract_ocr_cli_model
        tesseract_ocr_cli_model._parse_orientation = lambda df_osd: 0
    # pypdfium2 backend instead of Docling's default (docling-parse): Windows Smart App Control
    # blocks docling-parse's compiled reader ("An Application Control policy has blocked this file").
    # The text layer is not needed anyway: pages are OCR'd with Tesseract.
    from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend
    converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(
        pipeline_options=opts, backend=PyPdfiumDocumentBackend)})
    converter.ocr_langs = list(langs) if ocr else None   # find() reads every table cell again with these
    return converter


TABLE_DPI = 300
DASH = "-–—"


def _overlap(a, b):
    """Area shared by two boxes (x0, y0, x1, y1)."""
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def _rows(words):
    """Words of one cell (text, x0, y0, x1, y1) in reading order: grouped into lines by their
    height on the page (a word joins a line when it overlaps it vertically by half), then left to right."""
    lines = []
    for w in sorted(words, key=lambda w: w[2]):
        h = w[4] - w[2]
        line = next((l for l in lines if min(w[4], l["b"]) - max(w[2], l["t"]) > 0.5 * min(h, l["b"] - l["t"])), None)
        if line is None:
            lines.append({"t": w[2], "b": w[4], "words": [w]})
        else:
            line["words"].append(w)
            line["t"], line["b"] = min(line["t"], w[2]), max(line["b"], w[4])
    lines.sort(key=lambda l: l["t"])
    return [sorted(l["words"], key=lambda w: w[1]) for l in lines]


def _read_table(img, cells, codes, clean):
    """Read one table picture and put each word into the cell its box overlaps most.
    img: the table drawn at 300 dpi; cells: [(cell, box in img pixels)]. Returns {cell index: text}.
    The table lines are painted out first (they make Tesseract skip or garble the text next to
    them). The table is read twice, as one block of text and with automatic layout (each does
    better on some cells); per cell the reading with the higher average word confidence is kept.
    Words Tesseract read as English junk get the page text's clean-up (read again in the Indian
    language only, dropped if still not text)."""
    import pdf_text
    img = pdf_text.clear_form_marks(img)
    best = {}
    for psm in (6, 3):
        lines = pdf_text._read_lines(img, codes, psm)
        heights = sorted(w[5] for l in lines for w in l["words"])
        typical = heights[len(heights) // 2] if heights else 0
        per_cell = {}
        for l in lines:
            for word in l["words"]:
                text, conf, x, y, w, h = word
                box = (x, y, x + w, y + h)
                share, i = max(((_overlap(box, cb), i) for i, (_, cb) in enumerate(cells)), default=(0, None))
                if not share or share < 0.3 * w * h:
                    continue                                  # outside every cell: border noise
                words, confs = per_cell.setdefault(i, ([], []))
                confs.append(max(conf, 0))
                if text in DASH:
                    text = "-"
                elif clean:
                    text = clean(img, {"words": [word]}, typical)
                text = pdf_text.BOX_MARK.sub("", text) if text != "•" else ""
                if text:
                    words.append((text,) + box)
        for i, (words, confs) in per_cell.items():
            score = sum(confs) / len(confs)
            if words and (i not in best or score > best[i][0]):
                rows = _rows(words)
                best[i] = (score, " ".join(" ".join(w[0] for w in row) for row in rows))
    return {i: pdf_text.tidy(text) for i, (_, text) in best.items()}


def reread_tables(pdf, doc, items, langs):
    """Read the text of every table again, sharper than Docling's own OCR, and keep Docling's cells.
    Docling reads the whole page once at a lower resolution, with the table lines in the way and
    nothing to catch English junk words made of Odia/Hindi letters. Here each table is cut out of the
    page drawn at 300 dpi, its lines are painted out, it is read with Tesseract, and each word goes
    into the Docling cell its box overlaps most. A cell with no words read keeps Docling's text."""
    import pymupdf as fitz
    import pdf_text
    from concurrent.futures import ThreadPoolExecutor

    by_model = {v[0]: v[1] for v in pdf_text.LANGUAGES.values()}
    codes = "+".join(langs)
    indic = [c for c in langs if by_model.get(c, "Latin") != "Latin"]
    clean = None
    if indic:
        allowed = "".join(rf"\p{{Script={by_model[c]}}}" for c in indic)
        indic_codes = "+".join(indic)
        clean = lambda img, line, typical: pdf_text._clean_line(img, line, allowed, indic_codes, typical)

    pdf_doc = fitz.open(stream=pdf, filetype="pdf") if isinstance(pdf, bytes) else fitz.open(pdf)
    zoom = TABLE_DPI / 72
    pad = int(6 * zoom)                       # 6 points of margin around the table
    jobs, pages = [], {}
    for item in items:
        page_no = item.prov[0].page_no
        if page_no not in pages:
            pages[page_no] = pdf_text.render(pdf_doc[page_no - 1], TABLE_DPI)
        page = pages[page_no]
        height = doc.pages[page_no].size.height
        t = item.prov[0].bbox.to_top_left_origin(page_height=height)
        x0, y0 = max(0, int(t.l * zoom) - pad), max(0, int(t.t * zoom) - pad)
        x1, y1 = min(page.width, int(t.r * zoom) + pad), min(page.height, int(t.b * zoom) + pad)
        cells = []
        for cell in item.data.table_cells:
            if cell.bbox is not None:
                b = cell.bbox.to_top_left_origin(page_height=height)
                cells.append((cell, (b.l * zoom - x0, b.t * zoom - y0, b.r * zoom - x0, b.b * zoom - y0)))
        if cells and x1 - x0 > 8 and y1 - y0 > 8:
            jobs.append((page.crop((x0, y0, x1, y1)), cells))
    pdf_doc.close()

    def job(j):
        return _read_table(j[0], j[1], codes, clean)
    with ThreadPoolExecutor(max(1, pdf_text.OCR_WORKERS)) as pool:
        for (_, cells), texts in zip(jobs, pool.map(job, jobs)):
            for i, text in texts.items():
                cells[i][0].text = text


def find(pdf, converter, name="document.pdf", pages=None, min_size=40, keep_duplicates=False,
         want_tables=True, want_pictures=True):
    """Tables and pictures of one PDF, in page order.
    pdf: path or bytes. pages: set of page numbers (1-based) to keep, None = all.
    want_tables / want_pictures: False leaves that list empty (use the same values in build_converter).
    Returns (tables, images): tables = [{"page", "markdown", "rows", "caption", "bbox"}],
    images = [{"page", "image" (PIL)}].
    rows: the table's cells as lists of text, for Excel / CSV; a merged cell's text is repeated in
    every cell it covers, as in the Markdown.
    bbox: where the table sits, as fractions of the page width/height (left, top, right, bottom)."""
    from docling.datamodel.base_models import DocumentStream
    from docling_core.types.doc import PictureItem, TableItem

    source = DocumentStream(name=name, stream=io.BytesIO(pdf)) if isinstance(pdf, bytes) else str(pdf)
    kwargs = {"page_range": (min(pages), max(pages))} if pages else {}
    doc = converter.convert(source, **kwargs).document

    langs = getattr(converter, "ocr_langs", None)
    if langs and want_tables:
        found = [item for item, _ in doc.iterate_items() if isinstance(item, TableItem) and item.prov
                 and (not pages or item.prov[0].page_no in pages)]
        if found:
            reread_tables(pdf, doc, found, langs)

    tables, images, seen = [], [], set()
    for item, _ in doc.iterate_items():  # reading order = page order
        page = item.prov[0].page_no if getattr(item, "prov", None) else 0
        if pages and page not in pages:
            continue
        if isinstance(item, TableItem):
            if not want_tables:
                continue
            md = item.export_to_markdown(doc=doc).strip()
            if md:
                rows = [[cell._get_text(doc=doc) or "" for cell in row] for row in item.data.grid]
                tables.append({"page": page, "markdown": md, "rows": rows, "caption": item.caption_text(doc),
                               "bbox": _page_fractions(doc, item)})
        elif isinstance(item, PictureItem) and want_pictures:
            img = item.get_image(doc)
            if img is None or min(img.size) < min_size:
                continue  # stray specks and lines, not pictures
            key = hashlib.md5(img.convert("RGB").resize((32, 32)).tobytes()).hexdigest()
            if not keep_duplicates and key in seen:
                continue  # same logo/icon repeated on every page
            seen.add(key)
            images.append({"page": page, "image": img})
    return tables, images


def _page_fractions(doc, item):
    if not item.prov or item.prov[0].page_no not in doc.pages:
        return None
    prov = item.prov[0]
    size = doc.pages[prov.page_no].size
    box = prov.bbox.to_top_left_origin(page_height=size.height)
    return (box.l / size.width, box.t / size.height, box.r / size.width, box.b / size.height)


def remove_table_text(pages, tables, min_overlap=0.5):
    """Drop the text boxes that lie inside a table, so a table's content appears only in the tables file
    and not again as sentences. pages: output of pdf_text.extract (changed in place).
    A box is dropped when at least min_overlap of its area is inside a table. Returns boxes dropped."""
    by_page = {}
    for t in tables:
        if t.get("bbox"):
            by_page.setdefault(t["page"], []).append(t["bbox"])
    dropped = 0
    for p in pages:
        areas = by_page.get(p["page"])
        if not areas or not p.get("blocks"):
            continue
        keep = []
        for b in p["blocks"]:
            x0, y0, x1, y1 = b["bbox"]
            size = max(1e-9, (x1 - x0) * (y1 - y0))
            inside = sum(max(0, min(x1, t[2]) - max(x0, t[0])) * max(0, min(y1, t[3]) - max(y0, t[1]))
                         for t in areas)
            if inside / size >= min_overlap:
                dropped += 1
            else:
                keep.append(b)
        p["blocks"] = keep
        p["text"] = "\n\n".join(b["text"] for b in keep)
    return dropped


def tables_markdown(tables, title="Tables"):
    """One Markdown file holding every table. tables: [{"page", "markdown", optional "source"}]."""
    if not tables:
        return f"# {title}\n\nNo tables found.\n"
    parts = [f"# {title}\n"]
    for n, t in enumerate(tables, 1):
        where = f"{t['source']}, page {t['page']}" if t.get("source") else f"page {t['page']}"
        parts.append(f"## Table {n}\n\n<!-- {where} -->\n\n{t['markdown']}\n")
    return "\n".join(parts)


def _excel_value(text):
    """Numbers become real Excel numbers, but only when nothing is lost: 007, 1.10 and 1,200 stay text."""
    for kind in (int, float):
        try:
            if len(text) <= 15 and str(kind(text)) == text and text not in ("nan", "inf", "-inf"):
                return kind(text)
        except ValueError:
            pass
    return text


def tables_xlsx(tables, title="Tables"):
    """Excel workbook (bytes): a Contents sheet (where each table comes from), then one sheet per table."""
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter

    def fill(ws, rows):
        widths = {}
        for r, row in enumerate(rows, 1):
            for c, value in enumerate(row, 1):
                if isinstance(value, str):
                    value = _excel_value(ILLEGAL_CHARACTERS_RE.sub("", value))
                cell = ws.cell(r, c, value)
                if isinstance(value, str):
                    cell.data_type = "s"       # text starting with "=" is text, not a formula
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                widths[c] = max(widths.get(c, 0), len(str(value)))
        for c, width in widths.items():
            ws.column_dimensions[get_column_letter(c)].width = min(max(width + 2, 10), 50)

    wb = Workbook()
    contents = wb.active
    contents.title = "Contents"
    fill(contents, [[title], ["Sheet", "PDF", "Page", "Caption"]]
         + [[f"Table {n}", t.get("source", ""), t["page"], t.get("caption", "")] for n, t in enumerate(tables, 1)]
         + ([] if tables else [["No tables found."]]))
    contents["A1"].alignment = Alignment(wrap_text=False)
    contents.column_dimensions["A"].width = 12
    for cell in [contents["A1"]] + list(contents[2]):
        cell.font = Font(bold=True)
    for n, t in enumerate(tables, 1):
        fill(wb.create_sheet(f"Table {n}"), t["rows"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def table_csv(table):
    """One table as CSV (bytes). Starts with a BOM so Excel shows Odia, Hindi ... correctly."""
    buf = io.StringIO(newline="")
    csv.writer(buf).writerows(table["rows"])
    return buf.getvalue().encode("utf-8-sig")


TABLE_FORMATS = {"md": "Markdown (.md)", "excel": "Excel (.xlsx)", "csv": "CSV (.csv)"}


def table_files(tables, fmt="md", title="Tables"):
    """The tables in one of TABLE_FORMATS, as {file name: bytes}. Markdown and Excel are one file;
    CSV is one file per table, because tables have different columns."""
    if fmt == "md":
        return {"tables.md": tables_markdown(tables, title).encode("utf-8")}
    if fmt == "excel":
        return {"tables.xlsx": tables_xlsx(tables, title)}
    if fmt == "csv":
        return {f"tables/table_{n}.csv": table_csv(t) for n, t in enumerate(tables, 1)}
    raise ValueError(f"unknown table format: {fmt}")


def images_zip(images):
    """Zip (bytes) with image_1.png, image_2.png ... in the given order."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, im in enumerate(images, 1):
            png = io.BytesIO()
            im["image"].save(png, format="PNG")
            z.writestr(f"image_{n}.png", png.getvalue())
    return buf.getvalue()


def save(pdf, out_dir, converter, pages=None, keep_duplicates=False, want_tables=True, want_pictures=True,
         table_format="md"):
    """Command-line output for one PDF; only the files asked for are written.
    Returns (tables, images) counts."""
    tables, images = find(pdf, converter, pdf.name, pages, keep_duplicates=keep_duplicates,
                          want_tables=want_tables, want_pictures=want_pictures)
    out_dir.mkdir(parents=True, exist_ok=True)
    if want_tables:
        one_by_one = out_dir / "tables"
        if table_format != "excel":
            one_by_one.mkdir(exist_ok=True)
            for old in one_by_one.glob(f"table_*.{table_format}"):
                old.unlink()
        for file_name, content in table_files(tables, table_format, pdf.name).items():
            (out_dir / file_name).write_bytes(content)
        if table_format == "md":
            for n, t in enumerate(tables, 1):
                (one_by_one / f"table_{n}.md").write_text(
                    f"<!-- {pdf.name}, page {t['page']} -->\n\n{t['markdown']}\n", encoding="utf-8")
    if want_pictures:
        (out_dir / "images.zip").write_bytes(images_zip(images))
    return len(tables), len(images)


def parse_range(spec):
    if not spec:
        return None
    a, _, b = spec.partition("-")
    return set(range(int(a), int(b or a) + 1))


def main():
    ap = argparse.ArgumentParser(description="Save every table (Markdown, Excel or CSV) and picture (PNG in a zip) from PDFs.")
    ap.add_argument("input", help="a PDF file, or a folder of PDFs")
    ap.add_argument("-o", "--output", help="output folder (default: next to the PDF)")
    ap.add_argument("--lang", default="ori,eng", help="Tesseract language packs, comma separated (default ori,eng)")
    ap.add_argument("--pages", help="only these pages, e.g. 3-10")
    ap.add_argument("--only", choices=["tables", "pictures"],
                    help="get only the tables or only the pictures (default: both)")
    ap.add_argument("--table-format", choices=list(TABLE_FORMATS), default="md",
                    help="how to save the tables: md (default), excel (one sheet per table) "
                         "or csv (one file per table)")
    ap.add_argument("--no-ocr", action="store_true", help="skip OCR (only for PDFs with a real text layer)")
    ap.add_argument("--scale", type=float, default=2.0, help="image sharpness, 2.0 = 144 dpi (default)")
    ap.add_argument("--keep-duplicates", action="store_true",
                    help="keep pictures repeated on many pages (logos, margin icons)")
    a = ap.parse_args()

    src = Path(a.input)
    if src.is_dir():
        pdfs = sorted(p for p in src.iterdir() if p.suffix.lower() == ".pdf")
    elif src.is_file():
        pdfs = [src]
    else:
        sys.exit(f"Not found: {src}")
    if not pdfs:
        sys.exit(f"No PDF files in {src}")

    want = {"want_tables": a.only != "pictures", "want_pictures": a.only != "tables"}
    converter = build_converter(a.lang.split(","), ocr=not a.no_ocr, scale=a.scale,
                                tables=want["want_tables"], pictures=want["want_pictures"])
    for pdf in pdfs:
        out = Path(a.output) / pdf.stem if a.output else pdf.with_suffix("")
        print(f"{pdf.name}: reading ...", flush=True)
        n_tab, n_img = save(pdf, out, converter, parse_range(a.pages), a.keep_duplicates, **want,
                            table_format=a.table_format)
        counts = [f"{n_tab} tables"] * want["want_tables"] + [f"{n_img} images"] * want["want_pictures"]
        print(f"{pdf.name}: {', '.join(counts)} -> {out}")


if __name__ == "__main__":
    main()
