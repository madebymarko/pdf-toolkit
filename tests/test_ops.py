from pathlib import Path

import pymupdf
import pytest

from pdf_toolkit import ops
from pdf_toolkit.html2pdf import find_browser, html_to_pdf


def make_pdf(path: Path, pages: int, label: str = "page") -> Path:
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page()  # A4-ish default 595x842
        page.insert_text((72, 72), f"{label} {i + 1}", fontsize=24)
    doc.save(path)
    doc.close()
    return path


def make_image(path: Path, w: int = 400, h: int = 200, alpha: bool = False) -> Path:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), alpha)
    pix.clear_with(180)
    pix.set_dpi(96, 96)
    pix.save(path)
    return path


def pages(path: Path) -> int:
    with pymupdf.open(path) as doc:
        return doc.page_count


def test_merge(tmp_path):
    a = make_pdf(tmp_path / "a.pdf", 2, "A")
    b = make_pdf(tmp_path / "b.pdf", 3, "B")
    calls = []
    [out] = ops.merge_pdfs([a, b], tmp_path / "merged.pdf", progress=lambda d, t: calls.append((d, t)))
    assert pages(out) == 5
    with pymupdf.open(out) as doc:
        assert "A 1" in doc[0].get_text() and "B 3" in doc[4].get_text()
    assert calls[-1] == (2, 2)


def test_merge_needs_two(tmp_path):
    with pytest.raises(ops.PdfError):
        ops.merge_pdfs([make_pdf(tmp_path / "a.pdf", 1)], tmp_path / "m.pdf")


def test_split_each(tmp_path):
    src = make_pdf(tmp_path / "doc.pdf", 4)
    out = ops.split_pdf(src, tmp_path / "out", mode="each")
    assert [p.name for p in out] == [f"doc_p00{i}.pdf" for i in range(1, 5)]
    assert all(pages(p) == 1 for p in out)


def test_split_ranges(tmp_path):
    src = make_pdf(tmp_path / "doc.pdf", 10)
    out = ops.split_pdf(src, tmp_path / "out", mode="ranges", ranges="1-3, 5; 8-")
    assert [pages(p) for p in out] == [3, 1, 3]
    assert out[0].name == "doc_p001-003.pdf"


def test_split_every_n(tmp_path):
    src = make_pdf(tmp_path / "doc.pdf", 7)
    out = ops.split_pdf(src, tmp_path / "out", mode="every_n", every_n=3)
    assert [pages(p) for p in out] == [3, 3, 1]


@pytest.mark.parametrize("spec", ["0-2", "3-1", "1-11", "abc", "-", "", "1--2"])
def test_parse_ranges_invalid(spec):
    with pytest.raises(ops.PdfError):
        ops.parse_ranges(spec, 10)


def test_parse_ranges_open_ended():
    assert ops.parse_ranges("-2, 9-", 10) == [(0, 1), (8, 9)]


def test_split_does_not_overwrite(tmp_path):
    src = make_pdf(tmp_path / "doc.pdf", 1)
    first = ops.split_pdf(src, tmp_path / "out")
    second = ops.split_pdf(src, tmp_path / "out")
    assert first[0] != second[0] and second[0].name == "doc_p001 (2).pdf"


@pytest.mark.parametrize("dpi", [72, 150])
def test_pdf_to_jpg(tmp_path, dpi):
    src = make_pdf(tmp_path / "doc.pdf", 2)
    out = ops.pdf_to_jpg([src], tmp_path / "jpg", dpi=dpi)
    assert len(out) == 2 and all(p.suffix == ".jpg" for p in out)
    pix = pymupdf.Pixmap(str(out[0]))
    assert pix.width == round(595 * dpi / 72)


def test_extract_images(tmp_path):
    img = make_image(tmp_path / "pic.png", 300, 150)
    transparent = make_image(tmp_path / "alpha.png", 120, 120, alpha=True)
    doc = pymupdf.open()
    for _ in range(2):  # same image on two pages -> extracted once
        page = doc.new_page()
        page.insert_image(pymupdf.Rect(50, 50, 350, 200), filename=str(img))
    doc[1].insert_image(pymupdf.Rect(50, 300, 170, 420), filename=str(transparent))
    src = tmp_path / "with_images.pdf"
    doc.save(src)
    doc.close()

    out = ops.extract_images([src], tmp_path / "imgs")
    assert len(out) == 2
    sizes = sorted((pymupdf.Pixmap(str(p)).width, pymupdf.Pixmap(str(p)).height) for p in out)
    assert sizes == [(120, 120), (300, 150)]


def test_images_to_pdf_fit(tmp_path):
    imgs = [make_image(tmp_path / "wide.png", 400, 200), make_image(tmp_path / "tall.jpg", 200, 400)]
    [out] = ops.images_to_pdf(imgs, tmp_path / "out.pdf", page_size="fit")
    with pymupdf.open(out) as doc:
        assert doc.page_count == 2
        assert (round(doc[0].rect.width), round(doc[0].rect.height)) == (300, 150)  # 400px @96dpi


def test_images_to_pdf_a4_orientation(tmp_path):
    imgs = [make_image(tmp_path / "wide.png", 400, 200), make_image(tmp_path / "tall.png", 200, 400)]
    [out] = ops.images_to_pdf(imgs, tmp_path / "out.pdf", page_size="a4")
    with pymupdf.open(out) as doc:
        assert (doc[0].rect.width, doc[0].rect.height) == (842, 595)
        assert (doc[1].rect.width, doc[1].rect.height) == (595, 842)


def test_open_protected_pdf(tmp_path):
    src = tmp_path / "locked.pdf"
    doc = pymupdf.open()
    doc.new_page()
    doc.save(src, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")
    doc.close()
    with pytest.raises(ops.PdfError, match="password"):
        ops.page_count(src)


def test_not_a_pdf(tmp_path):
    img = make_image(tmp_path / "x.png")
    with pytest.raises(ops.PdfError, match="not a PDF"):
        ops.page_count(img)


@pytest.mark.skipif(find_browser() is None, reason="no Edge/Chrome installed")
def test_html_to_pdf(tmp_path):
    (tmp_path / "assets").mkdir()
    make_image(tmp_path / "assets" / "logo.png", 200, 100)
    html = tmp_path / "invoice.html"
    html.write_text(
        "<!doctype html><html><head><meta charset='utf-8'><title>t</title></head>"
        "<body style='background:#eef'><h1>Invoice 42 — Zürich</h1>"
        "<img src='assets/logo.png'></body></html>",
        encoding="utf-8",
    )
    [out] = html_to_pdf([html], tmp_path / "out", paper="a4")
    with pymupdf.open(out) as doc:
        assert doc.page_count >= 1
        assert round(doc[0].rect.width) == 595  # A4 applied
        assert "Invoice 42 — Zürich" in doc[0].get_text()
        assert doc[0].get_images(), "relative image should resolve via <base href>"
    # original untouched
    assert "<base" not in html.read_text(encoding="utf-8")
