# PDF to Dataset

Turn PDFs into clean sentence datasets for the languages of **Odisha, Assam and Himachal Pradesh**:
Odia, Assamese, Hindi, English, Bengali, Santali, Bodo, Garo and more.

**What it does**

- Reads the text inside a PDF, or uses **Tesseract OCR** on scanned pages
  (for example the Odia textbooks, where every line is stored as a picture).
- Splits the text into sentences and, for two or more languages, pairs each sentence with its
  translation using **LaBSE / BGE-M3**.
- Finds every **table** and **picture** in the PDFs with **Docling**.
- Hands you one zip with the Excel workbook, CSV files, extracted text, the tables (Markdown, Excel or CSV)
  and `images.zip`.
- Or gets **only the tables**, **only the pictures**, or both, without reading the rest of the PDF.

Everything runs on your own computer.

---

## Quick start

```
python -m venv .venv
.venv\Scripts\Activate.ps1                 # Windows   (Linux / macOS: source .venv/bin/activate)
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

You also need Tesseract OCR installed (step 1 below). The app opens at `http://localhost:8501`.

---

## Setup (one time)

**Requirements:** Python 3.10 to 3.13 (3.12 recommended), Tesseract OCR 5, about 8 GB of free disk space.

### Step 1: Install Tesseract OCR

**Windows**

1. Run the Tesseract installer from UB Mannheim.
2. On the *Choose Components* page, open **Additional language data** and tick the languages you
   need. For this project, at least **Oriya**, **Hindi**, **Assamese** and **Bengali**.
3. Keep the default folder `C:\Program Files\Tesseract-OCR`. The app finds it there by itself.

**Linux (Ubuntu / Debian)**

```
sudo apt install tesseract-ocr tesseract-ocr-ori tesseract-ocr-hin tesseract-ocr-asm tesseract-ocr-ben
```

**Check:** `tesseract --list-langs` should list `ori`, `hin`, `asm` and the others you chose.

### Step 2: Create a virtual environment

Open a terminal in the project folder.

**Windows (PowerShell)**

```
python -m venv .venv
.venv\Scripts\Activate.ps1
```

If PowerShell blocks the script, run this once in the same window and try again:

```
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
```

**Linux / macOS**

```
python3 -m venv .venv
source .venv/bin/activate
```

Your prompt now starts with `(.venv)`.

### Step 3: Install the Python packages

```
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

`requirements.txt` has everything: OCR, sentence alignment and Docling. The install takes a
few minutes because of PyTorch.

---

## Run the app

Every time you want to use it, open a terminal in the project folder and run:

```
.venv\Scripts\Activate.ps1                 # Windows   (Linux / macOS: source .venv/bin/activate)
python -m streamlit run app.py
```

On Windows you can simply double-click **`run_app.bat`** instead.

> **First build is slower.** The app fetches its models once (LaBSE about 1.8 GB, BGE-M3 about
> 2.3 GB, Docling about 500 MB) and reuses them afterwards.

---

## Use the app

First choose **what you want to get from the PDFs**: *Whole content* or
[only tables or pictures](#only-tables-or-pictures).

### Whole content

1. **Choose the settings** in the sidebar
   - **How to read pages:** *Automatic* suits most PDFs. Pick *OCR every page* if the text comes out wrong.
   - **Pages:** leave empty for the whole PDF, or type e.g. `1-5, 8`.
   - **OCR sharpness:** 300 is right for normal print; use 400 for small or faint text.
   - **Tables and pictures:** on by default; turn off for faster builds.
2. **Pick the dataset type**
   - *Monolingual:* one or more PDFs in one language.
   - *Parallel:* the same content in two languages.
   - *Multilingual:* the same content in three or more languages.
3. **Upload** a PDF for each document and choose its language. For parallel and multilingual
   datasets, document 1 is the main one (usually English); the others are matched to it.
4. **Name** the dataset and press **Build dataset**.
5. **Review** the result in the tabs. Rows highlighted in yellow have
   `needs_manual_review = Yes` (low match score, odd length, different numbers, wrong script ...).
   The **Tables and pictures** tab previews what was found.
6. **Download dataset (.zip)** gives you:

| File | Contents |
|---|---|
| `<name>.xlsx` | The dataset as an Excel workbook (with a README and Documents sheet) |
| `<name>.csv` | The same dataset as one CSV file |
| `text/` | The full text read from each PDF |
| `tables.md`, `tables.xlsx` or `tables/` | Every table in the PDFs, in the format picked under **Save tables as** (see [Table formats](#table-formats)) |
| `images.zip` | Every picture, named `image_1.png`, `image_2.png` ... in page order |

Text inside a table is saved only with the tables, not into the dataset, so table cells are not mixed
into sentences. Logos and icons that repeat on every page are kept only once.

### Only tables or pictures

No dataset is built and no sentences are aligned, so this is quicker. Docling must be installed.

1. Choose one:
   - *Only tables:* pick each PDF's language, because the words inside tables are read with Tesseract.
   - *Only pictures:* the fastest choice. It needs no language, OCR or Tesseract.
   - *Tables and pictures:* both, without the text.
2. Choose how many documents (up to 20) and upload the PDFs. **Pages** in the sidebar works here too;
   settings that are not used are greyed out.
3. Press the **Get ...** button, check the preview, pick a format under **Save tables as**, and
   download the tables and / or `<name>_images.zip`. If one PDF cannot be read, the app says which one and still gives you the rest.

### Table formats

Pick one under **Save tables as**, next to the download button. You can change it and download
again without reading the PDFs again.

| Format | What you get |
|---|---|
| Markdown | One file with every table, numbered Table 1, Table 2 ... |
| Excel | One workbook: a sheet per table, and a *Contents* sheet with each table's PDF and page |
| CSV | One file per table (`table_1.csv` ...), zipped when there is more than one |

The text of a merged cell is repeated in every cell it covers. In Excel, plain numbers are saved as
numbers; values that would change (such as `007`, `1.10` or `1,200`) stay as text.

---

## Command line

Without the app, from the activated environment:

```
python pdf_to_text.py book.pdf --lang odia              # PDF to text
python pdf_to_text.py folder_of_pdfs --lang assamese    # every PDF in a folder
python pdf_to_text.py --list                            # all supported languages

python extract_tables_images.py book.pdf -o out         # tables and pictures only
python extract_tables_images.py book.pdf --only tables
python extract_tables_images.py book.pdf --only pictures
python extract_tables_images.py book.pdf --only tables --table-format excel    # or csv, md
```

`extract_tables_images.py` writes `out/book/tables.md`, one file per table in `out/book/tables/`,
and `out/book/images.zip` (with `--only`, just the files you asked for).
`--table-format excel` writes `tables.xlsx` instead of the Markdown files; `csv` writes `tables/table_1.csv` ...

---

## Share the app

- **From your computer:** double-click `share_app.bat` (Windows). It gives a public link that works
  while the window stays open.
- **Streamlit Community Cloud:** deploy `app.py`; `packages.txt` installs Tesseract and its language
  packs there. The free tier has limited memory, so the large models may not fit.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| *Tesseract is not installed* | Install it (Step 1). If it lives in another folder, add that folder to your PATH. |
| *Missing language pack(s): ori* | Run the Tesseract installer again and tick that language. |
| *LaBSE is not installed* | Activate `.venv`, then run `python -m pip install -r requirements.txt` again. |
| *No such file: requirements.txt* | Your terminal is not in the project folder. `cd` into it first. |
| Sentences run together | A `\|` in the text always ends a sentence (in Odia, Hindi, Assamese it becomes `।`). |
| Odia / Assamese text has wrong letters | Choose *OCR every page* and set OCR sharpness to 400. |
| Tables or pictures could not be read | The first run needs internet to fetch Docling's models. Connect and build again. |
| `streamlit` is not recognised | The environment is not active. Run the activate command from Step 2. |
