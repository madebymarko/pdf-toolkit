"""PDF operations. Pure functions with no UI code, built on PyMuPDF.

Every function takes an optional ``progress(done, total)`` callback so the GUI
can drive a progress bar, and returns the list of files it wrote.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Iterable, Sequence

import pymupdf

Progress = Callable[[int, int], None] | None

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp", ".gif"}


class PdfError(Exception):
    """A user-facing error (bad input, protected file, invalid range...)."""


def _report(progress: Progress, done: int, total: int) -> None:
    if progress:
        progress(done, total)


def open_pdf(path: str | Path, password: str | None = None) -> pymupdf.Document:
    """Open a PDF, raising PdfError with a readable message on failure."""
    path = Path(path)
    try:
        doc = pymupdf.open(path)
    except Exception as exc:  # pymupdf raises a variety of types for bad files
        raise PdfError(f"Could not open {path.name}: {exc}") from exc
    if not doc.is_pdf:
        doc.close()
        raise PdfError(f"{path.name} is not a PDF file.")
    if doc.needs_pass and not (password and doc.authenticate(password)):
        doc.close()
        raise PdfError(f"{path.name} is password-protected.")
    return doc


def unique_path(path: Path) -> Path:
    """Return ``path`` or ``path`` with ' (2)', ' (3)'... so nothing is overwritten."""
    if not path.exists():
        return path
    n = 2
    while True:
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not candidate.exists():
            return candidate
        n += 1


# ---------------------------------------------------------------- merge

def merge_pdfs(inputs: Sequence[str | Path], output: str | Path, progress: Progress = None) -> list[Path]:
    if len(inputs) < 2:
        raise PdfError("Add at least two PDFs to merge.")
    output = Path(output)
    merged = pymupdf.open()
    try:
        for i, path in enumerate(inputs):
            with open_pdf(path) as src:
                merged.insert_pdf(src)
            _report(progress, i + 1, len(inputs))
        output.parent.mkdir(parents=True, exist_ok=True)
        merged.save(output, garbage=3, deflate=True)
    finally:
        merged.close()
    return [output]


# ---------------------------------------------------------------- split

def parse_ranges(spec: str, page_count: int) -> list[tuple[int, int]]:
    """Parse '1-3, 5, 8-' into 0-based inclusive (start, end) tuples.

    'N-' means N to the last page and '-N' means first page to N.
    """
    ranges: list[tuple[int, int]] = []
    for part in re.split(r"[,;]", spec):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d*)\s*-\s*(\d*)|(\d+)", part)
        if not m or part == "-":
            raise PdfError(f"Invalid range '{part}'. Use forms like 1-3, 5, 8-.")
        if m.group(3):
            start = end = int(m.group(3))
        else:
            start = int(m.group(1)) if m.group(1) else 1
            end = int(m.group(2)) if m.group(2) else page_count
        if start < 1 or end > page_count or start > end:
            raise PdfError(f"Range '{part}' is outside pages 1-{page_count}.")
        ranges.append((start - 1, end - 1))
    if not ranges:
        raise PdfError("Enter at least one page range.")
    return ranges


def split_pdf(
    input_path: str | Path,
    out_dir: str | Path,
    mode: str = "each",
    ranges: str = "",
    every_n: int = 1,
    progress: Progress = None,
) -> list[Path]:
    """Split a PDF. ``mode`` is 'each' (one file per page), 'ranges' or 'every_n'."""
    input_path, out_dir = Path(input_path), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    with open_pdf(input_path) as src:
        n = src.page_count
        if mode == "each":
            chunks = [(i, i) for i in range(n)]
        elif mode == "ranges":
            chunks = parse_ranges(ranges, n)
        elif mode == "every_n":
            if every_n < 1:
                raise PdfError("Pages per file must be at least 1.")
            chunks = [(i, min(i + every_n, n) - 1) for i in range(0, n, every_n)]
        else:
            raise ValueError(f"Unknown split mode: {mode}")

        for i, (start, end) in enumerate(chunks):
            label = f"p{start + 1:03d}" if start == end else f"p{start + 1:03d}-{end + 1:03d}"
            target = unique_path(out_dir / f"{input_path.stem}_{label}.pdf")
            part = pymupdf.open()
            part.insert_pdf(src, from_page=start, to_page=end)
            part.save(target, garbage=3, deflate=True)
            part.close()
            written.append(target)
            _report(progress, i + 1, len(chunks))
    return written


# ---------------------------------------------------------------- PDF -> JPG

def pdf_to_jpg(
    inputs: Sequence[str | Path],
    out_dir: str | Path,
    dpi: int = 150,
    quality: int = 90,
    progress: Progress = None,
) -> list[Path]:
    """Render every page of every input PDF to a JPG."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    docs = [(Path(p), open_pdf(p)) for p in inputs]
    total = sum(d.page_count for _, d in docs)
    written: list[Path] = []
    try:
        for path, doc in docs:
            for page in doc:
                pix = page.get_pixmap(dpi=dpi, alpha=False)
                target = unique_path(out_dir / f"{path.stem}_p{page.number + 1:03d}.jpg")
                pix.save(target, jpg_quality=quality)
                written.append(target)
                _report(progress, len(written), total)
    finally:
        for _, doc in docs:
            doc.close()
    return written


def _to_rgb_pixmap(doc: pymupdf.Document, xref: int, smask: int) -> pymupdf.Pixmap:
    pix = pymupdf.Pixmap(doc, xref)
    if smask:
        # Re-attach the soft mask so we can flatten transparency onto white.
        pix = pymupdf.Pixmap(pix, pymupdf.Pixmap(doc, smask))
    if pix.colorspace is None or pix.colorspace.n != 3 or pix.alpha:
        if pix.alpha:
            pix = _flatten_on_white(pix)
        else:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    return pix


def _flatten_on_white(pix: pymupdf.Pixmap) -> pymupdf.Pixmap:
    # Draw the transparent image onto a white RGB page and grab that pixmap.
    tmp = pymupdf.open()
    page = tmp.new_page(width=pix.width, height=pix.height)
    page.insert_image(page.rect, pixmap=pix)
    out = page.get_pixmap(alpha=False)
    tmp.close()
    return out


def extract_images(
    inputs: Sequence[str | Path],
    out_dir: str | Path,
    quality: int = 90,
    min_size: int = 16,
    progress: Progress = None,
) -> list[Path]:
    """Extract embedded images from every input PDF and save them as JPG.

    Images used on several pages are saved once. Images smaller than
    ``min_size`` pixels on either side (icons, spacer dots) are skipped.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for file_no, p in enumerate(inputs):
        path = Path(p)
        with open_pdf(path) as doc:
            seen: set[int] = set()
            count = 0
            for page in doc:
                for img in page.get_images(full=True):
                    xref, smask, width, height = img[0], img[1], img[2], img[3]
                    if xref in seen or width < min_size or height < min_size:
                        continue
                    seen.add(xref)
                    try:
                        pix = _to_rgb_pixmap(doc, xref, smask)
                    except Exception:
                        continue  # unsupported image type; skip rather than abort the batch
                    count += 1
                    target = unique_path(out_dir / f"{path.stem}_img{count:03d}.jpg")
                    pix.save(target, jpg_quality=quality)
                    written.append(target)
        _report(progress, file_no + 1, len(inputs))
    return written


# ---------------------------------------------------------------- images -> PDF

def images_to_pdf(
    inputs: Sequence[str | Path],
    output: str | Path,
    page_size: str = "fit",
    margin_mm: float = 10,
    progress: Progress = None,
) -> list[Path]:
    """Place each image on its own page.

    ``page_size`` is 'fit' (page matches the image) or 'a4' / 'letter'
    (orientation follows the image, image scaled to fit inside the margin).
    """
    if not inputs:
        raise PdfError("Add at least one image.")
    output = Path(output)
    out = pymupdf.open()
    try:
        for i, p in enumerate(inputs):
            path = Path(p)
            try:
                pix = pymupdf.Pixmap(str(path))
            except Exception as exc:
                raise PdfError(f"Could not read image {path.name}: {exc}") from exc
            if page_size == "fit":
                # Use the image's DPI when it has one, else assume 96 DPI.
                xres = pix.xres or 96
                yres = pix.yres or 96
                w, h = pix.width * 72 / xres, pix.height * 72 / yres
                page = out.new_page(width=w, height=h)
                page.insert_image(page.rect, filename=str(path))
            else:
                pw, ph = pymupdf.paper_size(page_size)
                if pix.width > pix.height:
                    pw, ph = ph, pw
                page = out.new_page(width=pw, height=ph)
                m = margin_mm * 72 / 25.4
                page.insert_image(pymupdf.Rect(m, m, pw - m, ph - m), filename=str(path), keep_proportion=True)
            _report(progress, i + 1, len(inputs))
        output.parent.mkdir(parents=True, exist_ok=True)
        out.save(output, garbage=3, deflate=True)
    finally:
        out.close()
    return [output]


def page_count(path: str | Path) -> int:
    with open_pdf(path) as doc:
        return doc.page_count


def filter_existing(paths: Iterable[str], extensions: set[str]) -> list[str]:
    """Keep paths that exist and have one of ``extensions`` (lowercase, with dot)."""
    return [p for p in paths if Path(p).is_file() and Path(p).suffix.lower() in extensions]
