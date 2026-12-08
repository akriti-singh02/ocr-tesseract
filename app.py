"""Streamlit app: PDFs -> sentence dataset (monolingual, parallel or multilingual),
or only the tables and / or pictures of the PDFs.

Run:  streamlit run app.py
"""

import copy
import hashlib
import io
import zipfile
from pathlib import Path

import pandas as pd
import pymupdf
import streamlit as st

import dataset
import extract_tables_images as assets
import pdf_text

st.set_page_config(page_title="PDF to dataset", page_icon="📄", layout="wide")


@st.cache_resource
def tesseract_status():
    exe = pdf_text.find_tesseract()
    return exe, (pdf_text.installed_packs() if exe else set())


def read_pdf(data, lang, pages, ocr_mode, dpi, can_ocr, progress=None):
    """Read one PDF. Kept for this browser session: building again with other alignment settings,
    or with the same file in another dataset, does not read (or OCR) the PDF a second time."""
    store = st.session_state.setdefault("read_cache", {})
    key = (hashlib.sha1(data).hexdigest(), lang, pages, ocr_mode, dpi, can_ocr)
    if key not in store:
        if len(store) >= 30:
            store.pop(next(iter(store)))
        store[key] = pdf_text.extract(data, [lang], pages, ocr_mode, dpi, can_ocr, progress=progress)
    return store[key]


@st.cache_resource
def docling_converter(codes, ocr, want_tables, want_pictures):
    return assets.build_converter(codes.split("+"), ocr=ocr, tables=want_tables, pictures=want_pictures)


def find_assets(data, name, lang, pages, can_ocr, want_tables=True, want_pictures=True):
    """Tables and / or pictures of one PDF (Docling), kept for this browser session like read_pdf.
    Pictures alone do not depend on the language or on OCR (lang can be None)."""
    if not want_tables:
        lang, can_ocr = None, False
    store = st.session_state.setdefault("asset_cache", {})
    key = (hashlib.sha1(data).hexdigest(), lang, tuple(sorted(pages)), can_ocr, want_tables, want_pictures)
    if key not in store:
        if len(store) >= 10:
            store.pop(next(iter(store)))
        codes = pdf_text.tesseract_codes([lang]) if lang else "eng"
        store[key] = assets.find(data, docling_converter(codes, can_ocr, want_tables, want_pictures), name,
                                 set(pages), want_tables=want_tables, want_pictures=want_pictures)
    return store[key]


def chosen_pages(data, spec):
    """Page numbers (1-based) picked by the Pages box, without reading the text of the PDF."""
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        if doc.needs_pass:
            raise ValueError("the PDF is password-protected")
        found = [i + 1 for i in pdf_text.parse_pages(spec, doc.page_count)]
        if not found:
            raise ValueError(f"no pages match '{spec}' (the PDF has {doc.page_count} pages)")
    return found


def choose_table_format():
    """Asked next to the download: changing it only writes the file again, the PDFs are not read again."""
    return st.radio("Save tables as", list(assets.TABLE_FORMATS), format_func=assets.TABLE_FORMATS.get,
                    horizontal=True, key="table_format",
                    help="Markdown: one file. Excel: one workbook with a sheet per table. "
                         "CSV: one file per table (more than one table comes as a zip).")


def tables_download(tables, fmt, name):
    """(data, file name, mime) for the tables download button: the file itself, or a zip of several."""
    files = assets.table_files(tables, fmt, f"{name}: tables")
    if len(files) == 1:
        (path, data), = files.items()
        mime = {"md": "text/markdown", "csv": "text/csv",
                "excel": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}[fmt]
        return data, f"{name}_tables{Path(path).suffix}", mime
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path, data in files.items():
            z.writestr(Path(path).name, data)
    return buf.getvalue(), f"{name}_tables_{fmt}.zip", "application/zip"


def show_tables(tables):
    for n, t in enumerate(tables, 1):
        st.markdown(f"**Table {n}** · {t['source']}, page {t['page']}")
        st.markdown(t["markdown"])


def show_pictures(images):
    st.image([im["image"] for im in images],
             caption=[f"image_{n}.png · page {im['page']}" for n, im in enumerate(images, 1)], width=160)


def main_table(tables):
    """The table the dataset is about: Sentences (monolingual), the pairs (parallel) or Multilingual."""
    return "Multilingual" if "Multilingual" in tables else next((t for t in tables if t != "Sentences"), "Sentences")


def bundle(out, table_format="md"):
    """One zip: the dataset as Excel and as CSV, the text of each PDF, the tables (in the chosen
    format) and images.zip."""
    buf = io.BytesIO()
    name = out["name"]
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{name}/{name}.xlsx",
                   dataset.to_xlsx(name, out["kind"], out["documents"], out["tables"], out["settings"]))
        z.writestr(f"{name}/{name}.csv", dataset.to_csv(out["tables"][main_table(out["tables"])]))
        for doc_id, txt in out["texts"].items():
            z.writestr(f"{name}/text/{doc_id}.txt", "\ufeff" + txt)
        if out.get("pdf_tables") is not None:
            for path, data in assets.table_files(out["pdf_tables"], table_format, f"{name}: tables").items():
                z.writestr(f"{name}/{path}", data)
            z.writestr(f"{name}/images.zip", assets.images_zip(out["pdf_images"]))
    return buf.getvalue()


@st.cache_resource
def labse_ok():
    return dataset.labse_available()


# ------------------------------------------------------------------ step 1: what to get
WHOLE = "Whole content"
GET_CHOICES = {WHOLE: "Text as a sentence dataset (Excel / CSV), with tables and pictures if you want them.",
               "Only tables": "Every table as Markdown, Excel or CSV. No dataset is built.",
               "Only pictures": "Every picture as PNG. Fastest: no OCR, no dataset.",
               "Tables and pictures": "Both, without the text. No dataset is built."}
st.title("📄 PDF to dataset")
st.write("For the languages of **Odisha, Assam and Himachal Pradesh**. "
         "Answer the questions below, upload the PDFs, then press the button at the end.")
st.subheader("1. What do you want to get from the PDFs?")
get = st.radio("What to get", list(GET_CHOICES), captions=list(GET_CHOICES.values()), key="get",
               label_visibility="collapsed")
whole = get == WHOLE
get_tables = get in ("Only tables", "Tables and pictures")
get_pictures = get in ("Only pictures", "Tables and pictures")

# ------------------------------------------------------------------ sidebar: settings
# Settings that only matter for the whole content are greyed out, not removed, for tables / pictures:
# Streamlit forgets the value of a setting that is not drawn.
st.sidebar.title("Settings")
state = st.sidebar.selectbox("State", ["All states"] + list(pdf_text.STATES),
                             help="Only narrows the language lists below. 'All states' shows every language.")
choices = pdf_text.ALL_ORDER if state == "All states" else pdf_text.STATES[state]


def lang_label(lang):
    where = pdf_text.states_of(lang)
    return f"{lang}  ·  {', '.join(where)}" if state == "All states" and where and len(where) < 3 else lang

if not whole:
    st.sidebar.caption(f"Greyed-out settings are not used for '{get}'.")
st.sidebar.subheader("Reading the PDFs")
mode_label = st.sidebar.radio(
    "How to read pages",
    ["Automatic (recommended)", "OCR every page", "Only copy text already in the PDF"], disabled=not whole,
    help="Automatic copies the text when the PDF has it and uses OCR only for scanned or garbled pages. "
         "Choose 'OCR every page' if the result looks wrong.")
ocr_mode = {"Automatic (recommended)": "auto", "OCR every page": "always",
            "Only copy text already in the PDF": "never"}[mode_label]
pages = st.sidebar.text_input("Pages (optional)", placeholder="e.g. 1-5, 8", help="Leave empty for all pages.")
dpi = st.sidebar.select_slider("OCR sharpness (DPI)", [200, 300, 400, 500, 600], value=300,
                               disabled=not whole,
                               help="Higher helps with small or faint print (footnotes, tables, poor scans) but "
                                    "is slower: 600 takes about twice as long as 300. For normal-size print 300 is "
                                    "usually as good, because Tesseract reads best when letters are 20-40 pixels tall.")

st.sidebar.subheader("Alignment")
MODEL_CHOICES = {"Automatic (best for each language)": "auto", "LaBSE": "labse", "BGE-M3": "bge-m3",
                 "LaBSE + BGE-M3 (average)": "both", "Offline (no download)": "offline"}
if labse_ok():
    model_label = st.sidebar.selectbox(
        "Alignment model", list(MODEL_CHOICES), disabled=not whole,
        help="Automatic uses LaBSE when it was trained on both languages (English, Hindi, Odia, Bengali, "
             "Punjabi, Telugu, Urdu, Nepali, Marathi) and the average of LaBSE and BGE-M3 for the others "
             "(Assamese, Garo, Santali ...). Each model is downloaded once (LaBSE about 1.8 GB, BGE-M3 about 2.3 GB).")
    model = MODEL_CHOICES[model_label]
else:
    model = "offline"
    problem = dataset.labse_problem() if whole else ""
    if not whole:
        pass                                  # no alignment, so nothing to warn about
    elif "No module named 'sentence_transformers'" in problem:
        st.sidebar.warning("LaBSE is not installed, so the much weaker offline scorer is used. This is expected "
                           "on the free online version; for better alignment run the app on a computer that has "
                           "it:\n\n`python -m pip install -r requirements.txt`")
    else:
        st.sidebar.warning("LaBSE is installed but cannot start, so the much weaker offline scorer is used. "
                           "Usually a version clash; fix it in a command window, then restart the app:\n\n"
                           "`python -m pip install -U torch sentence-transformers transformers huggingface_hub`"
                           f"\n\nError: {problem}")
own_threshold = st.sidebar.checkbox("Set the review threshold myself", value=False, disabled=not whole,
                                    help="Off: each model uses its own starting value (LaBSE 0.6, BGE-M3 0.65, "
                                         "average 0.6, offline 0.4).")
threshold = None
if own_threshold:
    threshold = st.sidebar.slider("Needs review below this similarity", 0.0, 1.0, 0.6 if model != "offline" else 0.4,
                                  0.05, disabled=not whole,
                                  help="Pairs with a lower similarity score are marked needs_manual_review = Yes.")
page_anchor = st.sidebar.radio(
    "How to match the documents",
    ["Automatic (recommended)", "Box by box", "Page by page", "Whole document"], disabled=not whole,
    help="Automatic: when the PDFs have the same number of pages, page N is matched with page N and text "
         "boxes in the same place on the page are aligned with each other (box by box). When the page "
         "counts differ, the whole documents are aligned as one piece.")
match = {"Automatic (recommended)": "auto", "Box by box": "box", "Page by page": "page",
         "Whole document": "document"}[page_anchor]

st.sidebar.subheader("Tables and pictures")
if assets.available():
    want_assets = st.sidebar.checkbox(
        "Save tables and pictures", value=True, disabled=not whole,
        help="Docling finds every table (saved as Markdown, Excel or CSV) and every picture (saved as image_1.png, "
             "image_2.png ... in images.zip) and puts them in the download zip. Adds about 5-20 seconds a "
             "page; the first run downloads Docling's models (about 500 MB).")
else:
    want_assets = False
    st.sidebar.caption("To also get tables and pictures (images.zip) in the download, install "
                       "Docling and restart the app:\n\n`python -m pip install -r requirements.txt`")

exe, packs = tesseract_status()
st.sidebar.markdown("---")
if exe:
    st.sidebar.success("Tesseract OCR found")
else:
    st.sidebar.warning("Tesseract is not installed: only PDFs that already contain text will work. "
                       "See README.md to install it.")

# ------------------------------------------------------------------ steps 2 and 3: dataset type, documents
step = 2
if whole:
    st.subheader("2. What kind of dataset are you uploading?")
    kind_label = st.radio(
        "Dataset type",
        ["Monolingual: one language", "Parallel: the same content in two languages",
         "Multilingual: the same content in three or more languages"],
        label_visibility="collapsed")
    kind = kind_label.split(":")[0].lower()
    step = 3
else:
    kind = "extract"       # each PDF is handled on its own: no dataset, no alignment
aligned = kind in ("parallel", "multilingual")

st.subheader(f"{step}. How many documents?")
if kind == "parallel":
    n_docs = 2
    st.write("Two documents: one in each language.")
elif kind == "multilingual":
    n_docs = st.number_input("Number of documents (one per language)", min_value=3, max_value=10, value=3)
else:
    n_docs = st.number_input("Number of documents", min_value=1, max_value=20, value=1)

# ------------------------------------------------------------------ upload
st.subheader(f"{step + 1}. Upload the documents")
if aligned:
    st.caption("Document 1 is the main document: every other document is aligned to it sentence by sentence. "
               "Put the English (or original) version first.")
default_order = (["English"] if "English" in choices else []) + [c for c in choices if c != "English"]
docs_in = []
cols_per_row = 3
for start in range(0, n_docs, cols_per_row):
    cols = st.columns(cols_per_row)
    for k in range(start, min(n_docs, start + cols_per_row)):
        with cols[k - start]:
            st.markdown(f"**Document {k + 1}**")
            lang = None
            if whole or get_tables:         # pictures need no language
                default = default_order[k % len(default_order)] if aligned else choices[0]
                lang = st.selectbox("Language", choices, index=choices.index(default),
                                    key=f"lang_{kind}_{state}_{k}", format_func=lang_label,
                                    help="Type to search, e.g. 'gar' for Garo.")
                note = pdf_text.LANGUAGES[lang][3]
                if note:
                    st.caption(f"{lang}: {note}.")
            f = st.file_uploader("PDF", type=["pdf"], key=f"file_{k}")
            docs_in.append({"language": lang, "file": f})

name = st.text_input("Name (used for file names)", value="my_dataset")
name = "".join(c if c.isalnum() or c in "-_" else "_" for c in name.strip()) or "dataset"

problems = []
if any(d["file"] is None for d in docs_in):
    problems.append("Upload a PDF for every document.")
if aligned and len({d["language"] for d in docs_in}) < len(docs_in):
    problems.append("Parallel and multilingual documents should each be in a different language.")
needed = set()
for d in docs_in:
    if d["language"]:
        needed |= set(pdf_text.tesseract_codes([d["language"]]).split("+"))
missing = sorted(needed - packs) if exe else []
if missing and (get_tables or (whole and ocr_mode != "never")):
    st.warning(f"Tesseract is missing language pack(s): {', '.join(missing)}. "
               + ("Scanned pages in these languages cannot be read." if whole else
                  "Tables on scanned pages in these languages will be empty.") + " See README.md.")
if not whole and not assets.available():
    problems.append("Getting tables or pictures needs Docling. Install it and restart the app: "
                    "`python -m pip install -r requirements.txt`")
for p in problems:
    st.info(p)
if aligned and model == "offline" and not labse_ok():
    st.warning("Alignment will use the offline scorer because LaBSE is not available (see the sidebar). "
               "Expect many wrong or unpaired sentences, especially for English with an Indian language.")

# ------------------------------------------------------------------ only tables and / or pictures
if not whole:
    # Kept per choice, so switching between the choices (or back to the dataset) loses nothing
    found_by_choice = st.session_state.setdefault("found", {})
    if st.button("Get " + get.removeprefix("Only ").lower(), type="primary", disabled=bool(problems)):
        found_by_choice.pop(get, None)
        can_ocr = bool(exe) and not missing
        found = {"name": name, "tables": [], "images": [], "failed": []}
        with st.status("Looking through the PDFs...", expanded=True) as status:
            for k, d in enumerate(docs_in, 1):
                f = d["file"]
                st.write(f"Document {k} of {len(docs_in)} ({f.name})"
                         + (": the first run downloads Docling's models..." if k == 1 else "..."))
                try:
                    data = f.getvalue()
                    t, im = find_assets(data, f.name, d["language"], chosen_pages(data, pages), can_ocr,
                                        get_tables, get_pictures)
                except Exception as e:      # damaged PDF, bad page range, no internet for the models ...
                    found["failed"].append(f"Document {k} ({f.name}) could not be read: {e}")
                    continue
                source = f"D{k} {f.name}"
                found["tables"] += [{**x, "source": source} for x in t]
                found["images"] += im
            if len(found["failed"]) == len(docs_in):
                status.update(label="Stopped", state="error")
            else:
                status.update(label="Done", state="complete", expanded=False)
                found_by_choice[get] = found
        if get not in found_by_choice:
            for message in found["failed"]:
                st.error(message)

    found = found_by_choice.get(get)
    if found:
        st.subheader(f"{step + 2}. Your {get.removeprefix('Only ').lower()}")
        for message in found["failed"]:
            st.warning(message)
        if get_tables:
            st.markdown(f"**Tables found: {len(found['tables'])}**")
            if found["tables"]:
                data, file_name, mime = tables_download(found["tables"], choose_table_format(), found["name"])
                st.download_button(f"⬇️ Download tables ({Path(file_name).suffix})", data, file_name, mime,
                                   type="primary")
                show_tables(found["tables"])
        if get_pictures:
            st.markdown(f"**Pictures found: {len(found['images'])}**")
            if found["images"]:
                st.download_button("⬇️ Download pictures (.zip)", assets.images_zip(found["images"]),
                                   f"{found['name']}_images.zip", "application/zip", type="primary")
                show_pictures(found["images"])
    st.stop()

# ------------------------------------------------------------------ build the dataset
if st.button("Build dataset", type="primary", disabled=bool(problems)):
    can_ocr = bool(exe) and not missing
    if ocr_mode == "always" and not can_ocr:
        st.error("'OCR every page' needs Tesseract with the language packs above.")
        st.stop()
    docs = []
    with st.status("Building the dataset...", expanded=True) as status:
        for k, d in enumerate(docs_in, 1):
            f = d["file"]
            bar = st.progress(0.0, text=f"Document {k} ({f.name}): reading")
            try:
                res = read_pdf(f.getvalue(), d["language"], pages, ocr_mode, dpi, can_ocr,
                               progress=lambda a, b, k=k, n=f.name: bar.progress(
                                   a / b, text=f"Document {k} ({n}): page {a} of {b}"))
                bar.progress(1.0, text=f"Document {k} ({f.name}): read")
            except Exception as e:             # damaged or password-protected PDF, bad page range
                status.update(label="Stopped", state="error")
                st.error(f"Document {k} ({f.name}) could not be read: {e}")
                st.stop()
            docs.append({"name": f.name, "language": d["language"], "pages": res})
        pdf_tables = pdf_images = None
        if want_assets:
            pdf_tables, pdf_images = [], []
            for k, (d, doc) in enumerate(zip(docs_in, docs), 1):
                st.write(f"Document {k} ({doc['name']}): finding tables and pictures"
                         + (" (the first run downloads Docling's models)..." if k == 1 else "..."))
                try:
                    t, im = find_assets(d["file"].getvalue(), doc["name"], d["language"],
                                        [r["page"] for r in doc["pages"]], can_ocr)
                except Exception as e:      # no internet for the models, damaged PDF ...
                    st.warning(f"Tables and pictures of document {k} could not be read: {e}")
                    continue
                pdf_tables += [{**x, "source": f"D{k} {doc['name']}"} for x in t]
                pdf_images += im
                if t:   # a table's text goes to the tables file only, not also into the sentences
                    doc["pages"] = copy.deepcopy(doc["pages"])   # keep the cached reading intact
                    dropped = assets.remove_table_text(doc["pages"], t)
                    if dropped:
                        st.write(f"Document {k}: left out {dropped} text box(es) inside tables "
                                 "(they are saved with the tables).")
        if kind != "monolingual":
            st.write("Splitting into sentences and aligning" + (" (the first run downloads the model)..."
                                                                 if model != "offline" else "..."))
        try:
            documents, tables, settings = dataset.build(kind, docs, model, match, threshold, progress=st.write)
        except Exception as e:
            status.update(label="Stopped", state="error")
            st.error(f"Alignment failed: {e}")
            st.stop()
        settings = {"dataset type": kind, "state": state, **settings}
        status.update(label="Dataset ready", state="complete", expanded=False)
    st.session_state["out"] = {"name": name, "kind": kind, "documents": documents, "tables": tables,
                               "settings": settings, "texts": {f"D{k}_{Path(d['name']).stem}": pdf_text.to_txt(d["pages"])
                                                               for k, d in enumerate(docs, 1)},
                               "pdf_tables": pdf_tables, "pdf_images": pdf_images}

# ------------------------------------------------------------------ results
out = st.session_state.get("out")
if out:
    st.subheader("5. Your dataset")
    tables, documents = out["tables"], out["documents"]
    main = main_table(tables)
    rows = tables[main]
    flagged = sum(r.get("needs_manual_review") == "Yes" for r in rows)
    c = st.columns(4)
    c[0].metric("Documents", len(documents))
    c[1].metric("Sentences", len(tables["Sentences"]))
    c[2].metric("Rows" if main == "Sentences" else ("Aligned rows" if main == "Multilingual" else "Pairs"), len(rows))
    c[3].metric("Need review", f"{flagged} ({flagged / max(1, len(rows)):.0%})")

    table_format = choose_table_format() if out.get("pdf_tables") else "md"
    d = st.columns([1, 2])
    d[0].download_button("⬇️ Download dataset (.zip)", bundle(out, table_format), f"{out['name']}.zip", "application/zip",
                         type="primary")
    with d[1]:
        inside = f"{out['name']}.xlsx, {out['name']}.csv, the text of each PDF"
        if out.get("pdf_tables") is not None:
            where = {"md": "tables.md", "excel": "tables.xlsx", "csv": "tables folder"}[table_format]
            inside += (f", {where} ({len(out['pdf_tables'])} tables)"
                       f" and images.zip ({len(out['pdf_images'])} pictures)")
        st.caption(f"Inside: {inside}.")
        st.caption(" · ".join(f"{k}: {v}" for k, v in out["settings"].items()))

    only_review = st.checkbox("Show only rows that need review")
    tab_names = ["Documents"] + list(tables) + ["Extracted text"]
    if out.get("pdf_tables") is not None:
        tab_names += ["Tables and pictures"]
    tabs = st.tabs(tab_names)
    with tabs[0]:
        st.dataframe(pd.DataFrame(documents), hide_index=True, use_container_width=True)
    for tab, (title, trows) in zip(tabs[1:], tables.items()):
        with tab:
            df = pd.DataFrame(trows).replace({"": None})   # "" next to numbers confuses the table view
            if only_review and "needs_manual_review" in df:
                df = df[df["needs_manual_review"] == "Yes"]
            if df.empty:
                st.write("No rows.")
                continue
            st.caption(f"{len(df)} rows")
            if "needs_manual_review" in df and len(df) <= 5000:   # shading is slow on very large tables
                df = df.style.apply(lambda r: ["background-color: #fff2cc" if r["needs_manual_review"] == "Yes"
                                               else "" for _ in r], axis=1)
            st.dataframe(df, hide_index=True, use_container_width=True, height=500)
    with tabs[len(tables) + 1]:
        for doc_id, txt in out["texts"].items():
            with st.expander(doc_id):
                st.text(txt[:20000] + ("\n... (download the .zip for the full text)" if len(txt) > 20000 else ""))
    if out.get("pdf_tables") is not None:
        with tabs[-1]:
            if not out["pdf_tables"] and not out["pdf_images"]:
                st.write("No tables or pictures found.")
            show_tables(out["pdf_tables"])
            if out["pdf_images"]:
                st.markdown("**Pictures**")
                show_pictures(out["pdf_images"])
