# PDF Toolkit

A small offline desktop app for everyday PDF jobs. You don't need to upload anything to an online tool.

| Tab | What it does |
|---|---|
| **Merge** | Combine PDFs in the order listed (reorder with Move up/down or Sort A–Z). |
| **Split** | One file per page, custom ranges (`1-3, 5, 8-`), or every N pages. |
| **PDF → JPG** | Render each page as a JPG (choose DPI and quality), **or** extract every image embedded in the PDF. |
| **Images → PDF** | JPG/PNG/BMP/TIFF/WebP → one PDF, one image per page. Page size is either "fit to image" or A4/Letter with a margin. |
| **HTML → PDF** | Prints local `.html` files (or URLs when online) using the Microsoft Edge that ships with Windows. |

Drag files or folders onto any list, or use **Add…**. Output goes to the **Save to folder** path. If that's empty, it goes next to the first input file. Existing files are never overwritten: a ` (2)` suffix is added instead.

## Run

Packaged app: `dist\PDFToolkit\PDFToolkit.exe`. You can copy the whole `dist\PDFToolkit` folder anywhere, including to another PC. Python isn't needed.

From source:
```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python main.py
```

## Build

```bash
powershell -ExecutionPolicy Bypass -File build.ps1
```
This runs the tests, then builds `dist\PDFToolkit\` (~70 MB) with PyInstaller. To check a build on any machine:
```bash
dist\PDFToolkit\PDFToolkit.exe --selftest C:\temp\pdftest
```
It writes `selftest.txt` with PASS/FAIL for each operation.

## Notes

- **Offline:** All PDF work runs locally with PyMuPDF. HTML → PDF runs Edge or Chrome headless with a throwaway profile. Local HTML files and their relative images and CSS load from disk. Fonts or scripts that the page loads from the internet won't load while you're offline.
- **Paper size / landscape** apply to local HTML files. URLs print with the site's own print settings.
- **Password-protected PDFs** are reported as an error. Remove the password first.
- Settings (last output folder and tab) are stored in `%APPDATA%\PDFToolkit\settings.json`.

## Layout

```
pdf_toolkit/ops.py       merge, split, render, extract, images→PDF (no UI)
pdf_toolkit/html2pdf.py  Edge/Chrome detection + headless print-to-pdf
pdf_toolkit/gui.py       Tkinter UI, background worker thread
main.py                  entry point (+ --selftest)
tests/test_ops.py        pytest suite
```
