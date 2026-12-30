"""Tkinter front end. One tab per tool; work runs on a background thread."""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable

from . import __version__, ops
from .html2pdf import find_browser, html_to_pdf

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
except Exception:  # drag-and-drop is optional; buttons still work without it
    TkinterDnD = None
    DND_FILES = None

PDF_EXT = {".pdf"}
HTML_EXT = {".html", ".htm", ".xhtml"}
SETTINGS_FILE = Path(os.environ.get("APPDATA", Path.home())) / "PDFToolkit" / "settings.json"
ASSET_DIR = Path(__file__).parent / "assets"


def load_settings() -> dict:
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_settings(settings: dict) -> None:
    try:
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    except OSError:
        pass


def open_folder(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 - opening Explorer on a local folder
    else:
        import subprocess

        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


class FileList(ttk.Frame):
    """Listbox of input files with add/remove/reorder buttons and drop support."""

    def __init__(self, master, extensions: set[str], filetypes, single: bool = False,
                 on_change: Callable[[], None] | None = None):
        super().__init__(master)
        self.extensions = extensions
        self.filetypes = filetypes
        self.single = single
        self.on_change = None  # set after the initial _refresh so it isn't called mid-construction
        self.items: list[str] = []

        hint = "Drop a file here" if single else "Drop files here, or use Add…"
        self.listbox = tk.Listbox(self, selectmode=tk.EXTENDED, height=4 if single else 10,
                                  activestyle="none", exportselection=False)
        scroll = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=scroll.set)
        self.placeholder = ttk.Label(self, text=hint, foreground="#888", background=self.listbox.cget("background"))

        buttons = ttk.Frame(self)
        ttk.Button(buttons, text="Add…", command=self.browse).pack(fill=tk.X, pady=(0, 4))
        ttk.Button(buttons, text="Remove", command=self.remove_selected).pack(fill=tk.X, pady=2)
        if not single:
            ttk.Button(buttons, text="Move up", command=lambda: self.move(-1)).pack(fill=tk.X, pady=2)
            ttk.Button(buttons, text="Move down", command=lambda: self.move(1)).pack(fill=tk.X, pady=2)
            ttk.Button(buttons, text="Sort A–Z", command=self.sort).pack(fill=tk.X, pady=2)
        ttk.Button(buttons, text="Clear", command=self.clear).pack(fill=tk.X, pady=2)

        self.listbox.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        buttons.grid(row=0, column=2, sticky="n", padx=(8, 0))
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.listbox.bind("<Delete>", lambda e: self.remove_selected())

        if TkinterDnD is not None:
            for widget in (self.listbox, self.placeholder):
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<Drop>>", self._on_drop)
        self._refresh()
        self.on_change = on_change

    def _on_drop(self, event):
        self.add(self.tk.splitlist(event.data))
        return event.action

    def browse(self):
        kwargs = {"title": "Choose file" if self.single else "Choose files", "filetypes": self.filetypes}
        paths = [filedialog.askopenfilename(**kwargs)] if self.single else filedialog.askopenfilenames(**kwargs)
        self.add([p for p in paths if p])

    def add(self, paths):
        expanded: list[str] = []
        for p in paths:
            path = Path(p)
            if path.is_dir():  # dropping a folder adds its matching files
                expanded += sorted(str(c) for c in path.iterdir() if c.suffix.lower() in self.extensions)
            elif path.suffix.lower() in self.extensions and path.is_file():
                expanded.append(str(path))
        rejected = len(paths) - len(expanded) if not any(Path(p).is_dir() for p in paths) else 0
        if self.single:
            self.items = expanded[:1] or self.items
        else:
            self.items += [p for p in expanded if p not in self.items]
        self._refresh()
        if rejected > 0:
            allowed = ", ".join(sorted(self.extensions))
            messagebox.showwarning("Skipped files", f"{rejected} file(s) skipped — accepted types: {allowed}")

    def add_raw(self, item: str):
        """Add a non-file entry such as a URL."""
        if item and item not in self.items:
            self.items.append(item)
            self._refresh()

    def remove_selected(self):
        for i in reversed(self.listbox.curselection()):
            del self.items[i]
        self._refresh()

    def move(self, step: int):
        sel = list(self.listbox.curselection())
        if not sel:
            return
        order = sel if step < 0 else list(reversed(sel))
        for i in order:
            j = i + step
            if 0 <= j < len(self.items) and j not in sel:
                self.items[i], self.items[j] = self.items[j], self.items[i]
                sel[sel.index(i)] = j
        self._refresh(select=sel)

    def sort(self):
        self.items.sort(key=lambda p: Path(p).name.lower())
        self._refresh()

    def clear(self):
        self.items.clear()
        self._refresh()

    def _refresh(self, select=()):
        self.listbox.delete(0, tk.END)
        for item in self.items:
            path = Path(item)
            self.listbox.insert(tk.END, f"{path.name}    —  {path.parent}" if path.is_file() else item)
        for i in select:
            self.listbox.selection_set(i)
        if self.items:
            self.placeholder.place_forget()
        else:
            self.placeholder.place(in_=self.listbox, relx=0.5, rely=0.5, anchor="center")
        if self.on_change:
            self.on_change()


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.settings = load_settings()
        self.events: queue.Queue = queue.Queue()
        self.last_output: Path | None = None
        self.run_buttons: list[ttk.Button] = []

        root.title(f"PDF Toolkit {__version__}")
        # Sizes are in physical pixels; scale them for high-DPI screens.
        scale = max(1.0, float(root.tk.call("tk", "scaling")) / (96 / 72))
        root.geometry(f"{int(780 * scale)}x{int(600 * scale)}")
        root.minsize(int(640 * scale), int(500 * scale))
        icon = ASSET_DIR / "icon.png"
        if icon.is_file():
            self._icon = tk.PhotoImage(file=str(icon))
            root.iconphoto(True, self._icon)

        style = ttk.Style()
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Run.TButton", padding=(16, 6))

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=(10, 0))
        self._build_merge()
        self._build_split()
        self._build_pdf_to_jpg()
        self._build_images_to_pdf()
        self._build_html_to_pdf()
        self._build_footer()
        if (tab := self.settings.get("tab")) is not None and tab < len(self.notebook.tabs()):
            self.notebook.select(tab)

        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.after(100, self._poll)

    # ------------------------------------------------------------ layout helpers

    def _tab(self, title: str, intro: str) -> ttk.Frame:
        frame = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(frame, text=f"  {title}  ")
        ttk.Label(frame, text=intro, foreground="#555", wraplength=680).pack(anchor="w", pady=(0, 8))
        return frame

    def _run_button(self, parent, text: str, command) -> ttk.Button:
        btn = ttk.Button(parent, text=text, style="Run.TButton", command=command)
        btn.pack(side=tk.RIGHT)
        self.run_buttons.append(btn)
        return btn

    def _options_row(self, parent) -> ttk.Frame:
        row = ttk.Frame(parent)
        row.pack(fill=tk.X, pady=(10, 0))
        return row

    # ------------------------------------------------------------ tabs

    def _build_merge(self):
        tab = self._tab("Merge", "Combine several PDFs into one, in the order listed.")
        self.merge_files = FileList(tab, PDF_EXT, [("PDF files", "*.pdf")])
        self.merge_files.pack(fill=tk.BOTH, expand=True)
        row = self._options_row(tab)
        ttk.Label(row, text="Output file name:").pack(side=tk.LEFT)
        self.merge_name = tk.StringVar(value="merged.pdf")
        ttk.Entry(row, textvariable=self.merge_name, width=30).pack(side=tk.LEFT, padx=6)
        self._run_button(row, "Merge PDFs", self.run_merge)

    def _build_split(self):
        tab = self._tab("Split", "Split one PDF into several files.")
        self.split_info = tk.StringVar()
        self.split_file = FileList(tab, PDF_EXT, [("PDF files", "*.pdf")], single=True,
                                   on_change=self._split_changed)
        self.split_file.pack(fill=tk.X)
        ttk.Label(tab, textvariable=self.split_info, foreground="#555").pack(anchor="w", pady=(4, 0))

        modes = ttk.LabelFrame(tab, text="Split mode", padding=10)
        modes.pack(fill=tk.X, pady=(10, 0))
        self.split_mode = tk.StringVar(value="each")
        self.split_ranges = tk.StringVar()
        self.split_n = tk.IntVar(value=2)
        ttk.Radiobutton(modes, text="Every page into its own file", value="each",
                        variable=self.split_mode).grid(row=0, column=0, sticky="w", pady=2)
        ttk.Radiobutton(modes, text="Page ranges (one file per range):", value="ranges",
                        variable=self.split_mode).grid(row=1, column=0, sticky="w", pady=2)
        ranges = ttk.Entry(modes, textvariable=self.split_ranges, width=30)
        ranges.grid(row=1, column=1, sticky="w", padx=6)
        ranges.bind("<FocusIn>", lambda e: self.split_mode.set("ranges"))
        ttk.Label(modes, text="e.g. 1-3, 5, 8-", foreground="#888").grid(row=1, column=2, sticky="w")
        ttk.Radiobutton(modes, text="Fixed number of pages per file:", value="every_n",
                        variable=self.split_mode).grid(row=2, column=0, sticky="w", pady=2)
        ttk.Spinbox(modes, from_=1, to=9999, textvariable=self.split_n, width=6,
                    command=lambda: self.split_mode.set("every_n")).grid(row=2, column=1, sticky="w", padx=6)

        row = self._options_row(tab)
        self._run_button(row, "Split PDF", self.run_split)

    def _split_changed(self):
        if not self.split_file.items:
            self.split_info.set("")
            return
        try:
            self.split_info.set(f"{ops.page_count(self.split_file.items[0])} pages")
        except ops.PdfError as exc:
            self.split_info.set(str(exc))

    def _build_pdf_to_jpg(self):
        tab = self._tab("PDF → JPG", "Turn each page into a JPG image, or pull out the pictures embedded in the PDF.")
        self.jpg_files = FileList(tab, PDF_EXT, [("PDF files", "*.pdf")])
        self.jpg_files.pack(fill=tk.BOTH, expand=True)

        opts = ttk.LabelFrame(tab, text="Options", padding=10)
        opts.pack(fill=tk.X, pady=(10, 0))
        self.jpg_mode = tk.StringVar(value="render")
        self.jpg_dpi = tk.StringVar(value="150")
        self.jpg_quality = tk.IntVar(value=90)
        ttk.Radiobutton(opts, text="Convert each page to JPG", value="render",
                        variable=self.jpg_mode).grid(row=0, column=0, sticky="w")
        ttk.Label(opts, text="Resolution (DPI):").grid(row=0, column=1, sticky="e", padx=(20, 4))
        ttk.Combobox(opts, textvariable=self.jpg_dpi, values=["72", "100", "150", "200", "300", "600"],
                     width=6).grid(row=0, column=2, sticky="w")
        ttk.Radiobutton(opts, text="Extract all images contained in the PDF", value="extract",
                        variable=self.jpg_mode).grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Label(opts, text="JPG quality:").grid(row=1, column=1, sticky="e", padx=(20, 4))
        ttk.Spinbox(opts, from_=10, to=100, increment=5, textvariable=self.jpg_quality,
                    width=6).grid(row=1, column=2, sticky="w")

        row = self._options_row(tab)
        self._run_button(row, "Convert to JPG", self.run_pdf_to_jpg)

    def _build_images_to_pdf(self):
        tab = self._tab("Images → PDF", "Put images (JPG, PNG, BMP, TIFF, WebP) into one PDF, one image per page.")
        types = [("Images", " ".join(f"*{e}" for e in sorted(ops.IMAGE_EXTENSIONS))), ("All files", "*.*")]
        self.img_files = FileList(tab, ops.IMAGE_EXTENSIONS, types)
        self.img_files.pack(fill=tk.BOTH, expand=True)

        opts = ttk.LabelFrame(tab, text="Options", padding=10)
        opts.pack(fill=tk.X, pady=(10, 0))
        self.img_page = tk.StringVar(value="Fit to image")
        self.img_margin = tk.IntVar(value=10)
        ttk.Label(opts, text="Page size:").grid(row=0, column=0, sticky="w")
        ttk.Combobox(opts, textvariable=self.img_page, state="readonly", width=14,
                     values=["Fit to image", "A4", "Letter"]).grid(row=0, column=1, sticky="w", padx=6)
        ttk.Label(opts, text="Margin (mm, A4/Letter):").grid(row=0, column=2, sticky="e", padx=(20, 4))
        ttk.Spinbox(opts, from_=0, to=50, textvariable=self.img_margin, width=5).grid(row=0, column=3, sticky="w")

        row = self._options_row(tab)
        ttk.Label(row, text="Output file name:").pack(side=tk.LEFT)
        self.img_name = tk.StringVar(value="images.pdf")
        ttk.Entry(row, textvariable=self.img_name, width=30).pack(side=tk.LEFT, padx=6)
        self._run_button(row, "Create PDF", self.run_images_to_pdf)

    def _build_html_to_pdf(self):
        tab = self._tab("HTML → PDF", "Print HTML files (or web pages, when online) to PDF using the Edge/Chrome "
                                      "already installed. Local files convert fully offline.")
        self.html_files = FileList(tab, HTML_EXT, [("HTML files", "*.html *.htm *.xhtml")])
        self.html_files.pack(fill=tk.BOTH, expand=True)

        url_row = ttk.Frame(tab)
        url_row.pack(fill=tk.X, pady=(8, 0))
        ttk.Label(url_row, text="Or a URL:").pack(side=tk.LEFT)
        self.html_url = tk.StringVar()
        url_entry = ttk.Entry(url_row, textvariable=self.html_url)
        url_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        url_entry.bind("<Return>", lambda e: self._add_url())
        ttk.Button(url_row, text="Add URL", command=self._add_url).pack(side=tk.LEFT)

        opts = ttk.LabelFrame(tab, text="Options (local files)", padding=10)
        opts.pack(fill=tk.X, pady=(10, 0))
        self.html_paper = tk.StringVar(value="A4")
        self.html_landscape = tk.BooleanVar(value=False)
        self.html_bg = tk.BooleanVar(value=True)
        ttk.Label(opts, text="Paper:").grid(row=0, column=0, sticky="w")
        ttk.Combobox(opts, textvariable=self.html_paper, state="readonly", width=8,
                     values=["A4", "A3", "Letter", "Legal"]).grid(row=0, column=1, sticky="w", padx=6)
        ttk.Checkbutton(opts, text="Landscape", variable=self.html_landscape).grid(row=0, column=2, padx=12)
        ttk.Checkbutton(opts, text="Print background colours/images",
                        variable=self.html_bg).grid(row=0, column=3)

        row = self._options_row(tab)
        browser = find_browser()
        ttk.Label(row, foreground="#888" if browser else "#c00",
                  text=f"Using {Path(browser).stem}" if browser else "Edge/Chrome not found").pack(side=tk.LEFT)
        self._run_button(row, "Convert to PDF", self.run_html_to_pdf)

    def _add_url(self):
        url = self.html_url.get().strip()
        if not url:
            return
        if not url.lower().startswith(("http://", "https://")):
            url = "https://" + url
        self.html_files.add_raw(url)
        self.html_url.set("")

    def _build_footer(self):
        footer = ttk.Frame(self.root, padding=(10, 8, 10, 10))
        footer.pack(fill=tk.X)

        out = ttk.Frame(footer)
        out.pack(fill=tk.X)
        ttk.Label(out, text="Save to folder:").pack(side=tk.LEFT)
        self.out_dir = tk.StringVar(value=self.settings.get("out_dir", ""))
        ttk.Entry(out, textvariable=self.out_dir).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        ttk.Button(out, text="Browse…", command=self._choose_out_dir).pack(side=tk.LEFT)
        ttk.Label(footer, text="Leave empty to save next to the first input file.",
                  foreground="#888").pack(anchor="w")

        status = ttk.Frame(footer)
        status.pack(fill=tk.X, pady=(8, 0))
        self.progress = ttk.Progressbar(status, mode="determinate", length=200)
        self.progress.pack(side=tk.LEFT)
        # Pack the button before the label so long status text can't push it off-screen.
        self.open_btn = ttk.Button(status, text="Open output folder", state=tk.DISABLED,
                                   command=lambda: self.last_output and open_folder(self.last_output))
        self.open_btn.pack(side=tk.RIGHT)
        self.status = tk.StringVar(value="Ready.")
        ttk.Label(status, textvariable=self.status, width=1).pack(side=tk.LEFT, padx=10, fill=tk.X, expand=True)

    def _choose_out_dir(self):
        folder = filedialog.askdirectory(initialdir=self.out_dir.get() or None)
        if folder:
            self.out_dir.set(folder)

    # ------------------------------------------------------------ running jobs

    def _output_dir(self, first_input: str) -> Path:
        chosen = self.out_dir.get().strip()
        if chosen:
            return Path(chosen)
        if first_input.lower().startswith(("http://", "https://")):
            return Path.home() / "Downloads"
        return Path(first_input).parent

    @staticmethod
    def _pdf_name(name: str, default: str) -> str:
        name = name.strip() or default
        return name if name.lower().endswith(".pdf") else name + ".pdf"

    def _start(self, label: str, items: list[str], job: Callable[[Path, ops.Progress], list[Path]]):
        if not items:
            messagebox.showinfo("Nothing to do", "Add some files first.")
            return
        out_dir = self._output_dir(items[0])
        for btn in self.run_buttons:
            btn.state(["disabled"])
        self.open_btn.state(["disabled"])
        self.progress.configure(value=0, maximum=1)
        self.status.set(f"{label}…")

        def progress(done: int, total: int):
            self.events.put(("progress", done, total))

        def worker():
            try:
                written = job(out_dir, progress)
                self.events.put(("done", label, out_dir, written))
            except ops.PdfError as exc:
                self.events.put(("error", str(exc)))
            except Exception as exc:  # unexpected: still report rather than die silently
                self.events.put(("error", f"{type(exc).__name__}: {exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def _poll(self):
        try:
            while True:
                event = self.events.get_nowait()
                kind = event[0]
                if kind == "progress":
                    _, done, total = event
                    self.progress.configure(maximum=max(total, 1), value=done)
                    self.status.set(f"Working… {done}/{total}")
                else:
                    for btn in self.run_buttons:
                        btn.state(["!disabled"])
                    if kind == "done":
                        _, label, out_dir, written = event
                        self.progress.configure(value=self.progress["maximum"])
                        self.last_output = written[0].parent if written else out_dir
                        self.open_btn.state(["!disabled"])
                        if written:
                            what = written[0].name if len(written) == 1 else f"{len(written)} files"
                            self.status.set(f"{label} done — saved {what} to {self.last_output}")
                        else:
                            self.status.set(f"{label} done — nothing to save (no images found).")
                    else:
                        self.progress.configure(value=0)
                        self.status.set("Failed.")
                        messagebox.showerror("Something went wrong", event[1])
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def run_merge(self):
        files = list(self.merge_files.items)
        name = self._pdf_name(self.merge_name.get(), "merged.pdf")
        self._start("Merge", files,
                    lambda out, p: ops.merge_pdfs(files, ops.unique_path(out / name), progress=p))

    def run_split(self):
        files = list(self.split_file.items)
        mode = self.split_mode.get()
        ranges = self.split_ranges.get()
        try:
            every_n = int(self.split_n.get())
        except (tk.TclError, ValueError):
            every_n = 0
        self._start("Split", files, lambda out, p: ops.split_pdf(
            files[0], out, mode=mode, ranges=ranges, every_n=every_n, progress=p))

    def run_pdf_to_jpg(self):
        files = list(self.jpg_files.items)
        try:
            dpi = int(self.jpg_dpi.get())
            quality = int(self.jpg_quality.get())
        except (tk.TclError, ValueError):
            messagebox.showerror("Invalid option", "DPI and quality must be whole numbers.")
            return
        dpi = max(36, min(dpi, 1200))
        quality = max(10, min(quality, 100))
        if self.jpg_mode.get() == "render":
            self._start("PDF → JPG", files,
                        lambda out, p: ops.pdf_to_jpg(files, out, dpi=dpi, quality=quality, progress=p))
        else:
            self._start("Image extraction", files,
                        lambda out, p: ops.extract_images(files, out, quality=quality, progress=p))

    def run_images_to_pdf(self):
        files = list(self.img_files.items)
        size = {"Fit to image": "fit", "A4": "a4", "Letter": "letter"}[self.img_page.get()]
        try:
            margin = float(self.img_margin.get())
        except (tk.TclError, ValueError):
            margin = 10
        name = self._pdf_name(self.img_name.get(), "images.pdf")
        self._start("Images → PDF", files, lambda out, p: ops.images_to_pdf(
            files, ops.unique_path(out / name), page_size=size, margin_mm=margin, progress=p))

    def run_html_to_pdf(self):
        if self.html_url.get().strip():
            self._add_url()
        files = list(self.html_files.items)
        paper = self.html_paper.get().lower()
        landscape, bg = self.html_landscape.get(), self.html_bg.get()
        self._start("HTML → PDF", files, lambda out, p: html_to_pdf(
            files, out, paper=paper, landscape=landscape, backgrounds=bg, progress=p))

    def _on_close(self):
        self.settings["out_dir"] = self.out_dir.get().strip()
        self.settings["tab"] = self.notebook.index(self.notebook.select())
        save_settings(self.settings)
        self.root.destroy()


def enable_dpi_awareness():
    if sys.platform == "win32":
        try:  # crisp text on high-DPI screens
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


def main():
    enable_dpi_awareness()
    root = TkinterDnD.Tk() if TkinterDnD is not None else tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
