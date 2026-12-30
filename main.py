import sys


def selftest(out_dir: str) -> int:
    """Run every operation on generated files and write a report.

    Used to check a packaged build: ``PDFToolkit.exe --selftest <folder>``.
    """
    import traceback
    from pathlib import Path

    import pymupdf

    from pdf_toolkit import ops
    from pdf_toolkit.html2pdf import find_browser, html_to_pdf

    work = Path(out_dir)
    work.mkdir(parents=True, exist_ok=True)
    pdf = work / "sample.pdf"
    doc = pymupdf.open()
    for i in range(3):
        doc.new_page().insert_text((72, 72), f"Self-test page {i + 1}")
    doc.save(pdf)
    doc.close()
    img = work / "sample.png"
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 300, 200), False)
    pix.clear_with(200)
    pix.save(img)
    with_img = work / "with_image.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_image(pymupdf.Rect(50, 50, 350, 250), filename=str(img))
    doc.save(with_img)
    doc.close()
    html = work / "sample.html"
    html.write_text("<html><head></head><body><h1>Self-test HTML</h1><img src='sample.png'></body></html>")

    checks = {
        "merge": lambda: ops.merge_pdfs([pdf, pdf], work / "out" / "merged.pdf"),
        "split": lambda: ops.split_pdf(pdf, work / "out", mode="ranges", ranges="1, 2-3"),
        "pdf_to_jpg": lambda: ops.pdf_to_jpg([pdf], work / "out", dpi=100),
        "extract_images": lambda: ops.extract_images([with_img], work / "out"),
        "images_to_pdf": lambda: ops.images_to_pdf([img], work / "out" / "images.pdf", page_size="a4"),
        "html_to_pdf": lambda: html_to_pdf([html], work / "out"),
    }
    lines, failed = [f"browser: {find_browser()}"], 0
    for name, check in checks.items():
        try:
            written = check()
            lines.append(f"PASS {name}: {', '.join(p.name for p in written)}")
        except Exception:
            failed += 1
            lines.append(f"FAIL {name}:\n{traceback.format_exc()}")
    try:
        from tkinterdnd2 import TkinterDnD

        root = TkinterDnD.Tk()  # loads the tkdnd Tcl extension
        root.destroy()
        lines.append("PASS drag_and_drop")
    except Exception:
        failed += 1
        lines.append(f"FAIL drag_and_drop:\n{traceback.format_exc()}")
    (work / "selftest.txt").write_text("\n".join(lines), encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--selftest":
        sys.exit(selftest(sys.argv[2]))
    from pdf_toolkit.gui import main

    main()
