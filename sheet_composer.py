"""Sheet composer.

Places two sources (PDF, image or text) on A5, A4, A3 or custom-size sheets,
with live preview, PDF export, printing and persistent settings.
Requires: pip install pymupdf pyside6

License: GNU AGPL-3.0 (see LICENSE).
"""

__version__ = "1.0.1"

import logging
import math
import os
import re
import sys
import tempfile
from contextlib import ExitStack
from logging.handlers import RotatingFileHandler
from dataclasses import dataclass
from pathlib import Path


def _install_mupdf_source_hook() -> None:
    """Make 'pymupdf.mupdf' importable from a plain source file.

    The EXE build ships pymupdf/mupdf.py as source (it is too large to be
    compiled to C). Compiled packages do not search their folder for source
    modules, so a small finder loads the file directly. When the file does not
    exist next to this script (normal Python run), nothing happens.
    """
    import importlib.abc
    import importlib.util

    mupdf_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "pymupdf", "mupdf.py"
    )
    if not os.path.isfile(mupdf_path):
        return

    class _MupdfSourceFinder(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname, path=None, target=None):
            if fullname == "pymupdf.mupdf":
                return importlib.util.spec_from_file_location(fullname, mupdf_path)
            return None

    sys.meta_path.insert(0, _MupdfSourceFinder())


_install_mupdf_source_hook()

import pymupdf  # noqa: E402  (must come after the hook)
from PySide6.QtCore import (
    QBuffer,
    QIODevice,
    QMarginsF,
    QRectF,
    QSettings,
    QSizeF,
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QImage,
    QPageLayout,
    QPageSize,
    QPainter,
    QPen,
    QPixmap,
    QTransform,
)
from PySide6.QtPrintSupport import QAbstractPrintDialog, QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

MM_TO_PT = 72.0 / 25.4
A5_LONG = 210.0 * MM_TO_PT
A5_SHORT = 148.0 * MM_TO_PT

# Standard sheets: name -> (long side, short side) in mm
PAPER_SIZES: dict[str, tuple[float, float]] = {
    "A5": (210.0, 148.0),
    "A4": (297.0, 210.0),
    "A3": (420.0, 297.0),
}
CUSTOM_PAPER = "custom"
CUSTOM_MIN_MM = 50.0
CUSTOM_MAX_MM = 1000.0
MAX_PRINT_PIXELS = 80_000_000  # cap for full-page rasters sent to the printer

SETTINGS_ORG = "SheetComposer"
SETTINGS_APP = "SheetComposer"


@dataclass(frozen=True)
class PageSpec:
    """Sheet size in millimetres, already oriented (width x height as printed)."""

    name: str
    width_mm: float
    height_mm: float

    def __post_init__(self) -> None:
        if not (
            math.isfinite(self.width_mm)
            and math.isfinite(self.height_mm)
            and self.width_mm > 0
            and self.height_mm > 0
        ):
            raise ValueError(
                f"Sheet size must be finite and positive (got {self.width_mm} x {self.height_mm} mm)."
            )

    @property
    def width_pt(self) -> float:
        return self.width_mm * MM_TO_PT

    @property
    def height_pt(self) -> float:
        return self.height_mm * MM_TO_PT

    @property
    def is_landscape(self) -> bool:
        return self.width_mm >= self.height_mm


def make_page_spec(
    paper: str, landscape: bool, custom_w_mm: float = 210.0, custom_h_mm: float = 148.0
) -> PageSpec:
    """Build a PageSpec from a standard name (+orientation) or from custom sizes."""
    if paper == CUSTOM_PAPER:
        # Custom sheets are used exactly as entered (width x height)
        width, height = float(custom_w_mm), float(custom_h_mm)
        in_range = (
            CUSTOM_MIN_MM <= width <= CUSTOM_MAX_MM and CUSTOM_MIN_MM <= height <= CUSTOM_MAX_MM
        )  # NaN fails both comparisons
        if not in_range:
            raise ValueError(
                f"Custom sheet sides must be between {CUSTOM_MIN_MM:g} and {CUSTOM_MAX_MM:g} mm "
                f"(got {width} x {height})."
            )
        return PageSpec("Custom", width, height)
    long_mm, short_mm = PAPER_SIZES.get(paper, PAPER_SIZES["A5"])
    name = paper if paper in PAPER_SIZES else "A5"
    return PageSpec(name, long_mm, short_mm) if landscape else PageSpec(name, short_mm, long_mm)


PAGE_A5_LANDSCAPE = make_page_spec("A5", True)

# Sheet suffix appended to output names: "_A4", "_250x400mm", ...
SHEET_SUFFIX_RE = re.compile(r"_(?:A5|A4|A3|Custom|\d+(?:\.\d+)?x\d+(?:\.\d+)?mm)$")


def sheet_tag(sheet: PageSpec) -> str:
    """Short text identifying a sheet in file names: 'A4' or '250x400mm'."""
    if sheet.name == "Custom":
        return f"{sheet.width_mm:g}x{sheet.height_mm:g}mm"
    return sheet.name


log = logging.getLogger("sheet_composer")


def setup_logging() -> Path | None:
    """Log to %LOCALAPPDATA%\\SheetComposer\\sheet_composer.log; return the file path.

    The EXE has no console, so this file is the only place where warnings and
    unhandled exceptions can be inspected. Never raises.
    """
    try:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "SheetComposer"
        base.mkdir(parents=True, exist_ok=True)
        log_path = base / "sheet_composer.log"
        handler = RotatingFileHandler(log_path, maxBytes=256_000, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)

        def _log_unhandled(exc_type, exc, tb) -> None:
            log.critical("Unhandled exception", exc_info=(exc_type, exc, tb))
            sys.__excepthook__(exc_type, exc, tb)

        sys.excepthook = _log_unhandled
        return log_path
    except OSError:
        return None


def _setting(st: QSettings, key: str, default, value_type: type):
    """Read one setting; an invalid stored value is logged and replaced by the default."""
    raw = st.value(key, None)
    if raw is None:
        return default
    try:
        if value_type is bool:
            text = str(raw).strip().lower()
            if text in ("true", "1"):
                return True
            if text in ("false", "0"):
                return False
            raise ValueError(text)
        if value_type is float:
            number = float(raw)
            if not math.isfinite(number):
                raise ValueError(raw)
            return number
        return value_type(raw)
    except (TypeError, ValueError):
        log.warning("Ignoring invalid setting %s=%r (using default %r)", key, raw, default)
        return default


def open_settings() -> QSettings:
    """Per-user INI file (on Windows: %APPDATA%\\SheetComposer\\SheetComposer.ini)."""
    return QSettings(
        QSettings.Format.IniFormat, QSettings.Scope.UserScope, SETTINGS_ORG, SETTINGS_APP
    )
PREVIEW_DPI = 130
OUTPUT_DPI = 300
PREVIEW_DEBOUNCE_MS = 180

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
TEXT_EXTS = {".txt", ".md", ".csv", ".log"}


@dataclass(frozen=True)
class PlacementPlan:
    """Result of the layout search: mode, rotations, target rectangles and scales."""
    mode: str
    rot_a: int
    rot_b: int
    rect_a: pymupdf.Rect
    rect_b: pymupdf.Rect
    scale_a: float
    scale_b: float
    total_area: float


@dataclass(frozen=True)
class TextStyle:
    """Font and paragraph settings used to render text sources."""
    font_name: str = "helv"
    font_file: str | None = None
    font_size: float = 11.0
    align: str = "left"  # "left" | "center" | "right" | "justified"
    bullets: bool = False


@dataclass
class SlotSource:
    """One input slot: a PDF, an image or a text, always held as a PyMuPDF document."""
    kind: str  # "pdf" | "image" | "text"
    label: str
    doc: pymupdf.Document
    raw_text: str = ""
    file_path: str | None = None
    text_style: TextStyle = TextStyle()

    def close(self) -> None:
        """Release the underlying document."""
        if self.doc is not None:
            self.doc.close()


def _discover_system_fonts() -> list[tuple[str, str, str | None]]:
    """Return (visible_label, pdf_font_name, font_file_path_or_None) entries."""
    entries: list[tuple[str, str, str | None]] = [
        ("Helvetica (PDF)", "helv", None),
        ("Times (PDF)", "tiro", None),
        ("Courier (PDF)", "cour", None),
    ]
    seen_labels = {x[0] for x in entries}
    # Windows font folders: system-wide and per-user installs
    windir = os.environ.get("WINDIR", "C:/Windows")
    local_appdata = os.environ.get("LOCALAPPDATA")
    font_dirs = [Path(windir) / "Fonts"]
    if local_appdata:
        font_dirs.append(Path(local_appdata) / "Microsoft" / "Windows" / "Fonts")
    for fdir in font_dirs:
        if not fdir.exists():
            continue
        for ext in ("*.ttf", "*.otf"):
            for path in fdir.rglob(ext):
                try:
                    pymupdf.Font(fontfile=str(path))
                except Exception:
                    continue
                fam = QFontDatabase.applicationFontFamilies(
                    QFontDatabase.addApplicationFont(str(path))
                )
                label = fam[0] if fam else path.stem
                if label in seen_labels:
                    label = f"{label} ({path.stem})"
                if label not in seen_labels:
                    seen_labels.add(label)
                    safe_name = (
                        "".join(ch if ch.isalnum() else "_" for ch in f"{label}_{path.stem}")[:32]
                        or "CustomFont"
                    )
                    entries.append((label, safe_name, str(path)))
    return entries


def _load_pymupdf_font(style: TextStyle) -> pymupdf.Font:
    """Load the font described by style (file first, then built-in name)."""
    if style.font_file and os.path.exists(style.font_file):
        return pymupdf.Font(fontfile=style.font_file)
    return pymupdf.Font(style.font_name or "helv")


def _find_fallback_font(candidates: list[tuple[str, str, str | None]]) -> pymupdf.Font | None:
    """Pick a broad-coverage font for characters missing from the primary font."""
    preferred_names = ("dejavusans", "arial", "segoeui", "liberation", "noto", "calibri", "tahoma")
    for label, _fname, fpath in candidates:
        if fpath and os.path.exists(fpath):
            low = f"{label} {Path(fpath).name}".lower()
            if any(p in low for p in preferred_names):
                try:
                    return pymupdf.Font(fontfile=fpath)
                except Exception:
                    continue
    for _label, _fname, fpath in candidates:
        if fpath and os.path.exists(fpath):
            try:
                return pymupdf.Font(fontfile=fpath)
            except Exception:
                continue
    return None


def _find_missing_glyphs(
    text: str,
    primary_font: pymupdf.Font,
    fallback_font: pymupdf.Font | None,
) -> list[str]:
    """Return characters that neither the primary nor the fallback font can draw."""
    missing: list[str] = []
    for ch in text:
        if ch in ("\n", "\r", "\t", " "):
            continue
        code = ord(ch)
        has_primary = primary_font.has_glyph(code)
        has_fallback = fallback_font is not None and fallback_font.has_glyph(code)
        if not has_primary and not has_fallback and ch not in missing:
            missing.append(ch)
    return missing


def _pick_font_for_char(
    ch: str,
    primary_font: pymupdf.Font,
    fallback_font: pymupdf.Font | None,
) -> pymupdf.Font:
    """Choose the primary font if it has the glyph, else the fallback."""
    code = ord(ch)
    if primary_font.has_glyph(code):
        return primary_font
    if fallback_font is not None and fallback_font.has_glyph(code):
        return fallback_font
    return primary_font


def _char_width(
    ch: str,
    font_size: float,
    primary_font: pymupdf.Font,
    fallback_font: pymupdf.Font | None,
) -> float:
    """Width of one character, using '?' metrics when no font has the glyph."""
    fnt = _pick_font_for_char(ch, primary_font, fallback_font)
    code = ord(ch)
    if not fnt.has_glyph(code) and fnt.has_glyph(ord("?")):
        return fnt.text_length("?", fontsize=font_size)
    return fnt.text_length(ch, fontsize=font_size)


def _measure_text(
    text: str,
    font_size: float,
    primary_font: pymupdf.Font,
    fallback_font: pymupdf.Font | None,
) -> float:
    """Total width of text in points, character by character."""
    if not text:
        return 0.0
    return sum(_char_width(ch, font_size, primary_font, fallback_font) for ch in text)


def _tw_append(
    tw: pymupdf.TextWriter,
    text: str,
    x0: float,
    y_baseline: float,
    font_size: float,
    primary_font: pymupdf.Font,
    fallback_font: pymupdf.Font | None,
) -> float:
    """Append text to a TextWriter char by char (font fallback); return the end x."""
    cursor_x = x0
    for ch in text:
        code = ord(ch)
        fnt = _pick_font_for_char(ch, primary_font, fallback_font)
        draw_ch = ch if fnt.has_glyph(code) else ("?" if fnt.has_glyph(ord("?")) else ch)
        tw.append(pymupdf.Point(cursor_x, y_baseline), draw_ch, font=fnt, fontsize=font_size)
        cursor_x += fnt.text_length(draw_ch, fontsize=font_size)
    return cursor_x


def _validate_layout(margin_mm: float, gap_mm: float, sheet: PageSpec) -> None:
    """Raise ValueError if margin/gap are invalid or leave no usable area."""
    values = (margin_mm, gap_mm)
    if not all(math.isfinite(float(value)) for value in values):
        raise ValueError("Margins and center gap must be valid finite numbers.")
    if margin_mm < 0 or gap_mm < 0:
        raise ValueError("Margins and center gap cannot be negative.")

    page_w, page_h = sheet.width_pt, sheet.height_pt
    margin = margin_mm * MM_TO_PT
    gap = gap_mm * MM_TO_PT
    if page_w - 2 * margin - gap <= 10 or page_h - 2 * margin - gap <= 10:
        raise ValueError("Margins and center gap are too large for the selected sheet.")


def _normalized_path(path: str) -> str:
    """Absolute, case-normalized path for reliable comparisons on Windows."""
    return os.path.normcase(os.path.abspath(os.path.expanduser(path)))


def _ensure_output_is_safe(
    src_a: SlotSource | None, src_b: SlotSource | None, output_pdf: str
) -> None:
    """Refuse to overwrite one of the source files."""
    if not output_pdf:
        raise ValueError("Output PDF path is not specified.")
    out_path = _normalized_path(output_pdf)
    for src in (src_a, src_b):
        if src and src.file_path:
            if out_path == _normalized_path(src.file_path):
                raise ValueError("Output file matches one of the source files.")
            if os.path.exists(output_pdf):
                try:
                    if os.path.samefile(output_pdf, src.file_path):
                        raise ValueError("Output file is the same file as a source file.")
                except FileNotFoundError:
                    pass


def _qimage_to_png_bytes(qimg: QImage) -> bytes:
    """Encode a QImage as PNG bytes."""
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    if not qimg.save(buf, "PNG"):
        raise ValueError("Failed to encode image as PNG.")
    return bytes(buf.data())


def _build_doc_from_qimage(qimg: QImage) -> pymupdf.Document:
    """Wrap a QImage in a one-page PDF (1 pt per image pixel)."""
    if qimg.isNull():
        raise ValueError("The provided image is invalid or empty.")
    png_bytes = _qimage_to_png_bytes(qimg)
    doc = pymupdf.open()
    try:
        w_pt = max(1.0, float(qimg.width()))
        h_pt = max(1.0, float(qimg.height()))
        page = doc.new_page(width=w_pt, height=h_pt)
        page.insert_image(pymupdf.Rect(0, 0, w_pt, h_pt), stream=png_bytes)
        return doc
    except Exception:
        doc.close()
        raise


def _format_text_lines(raw_text: str, bullets: bool) -> list[str]:
    """Split text into lines, optionally prefixing each non-empty line with a bullet."""
    normalized = raw_text.replace("\r\n", "\n").strip("\n")
    lines = normalized.split("\n")
    if not bullets:
        return lines

    formatted: list[str] = []
    for line in lines:
        stripped = line.lstrip()
        if not stripped:
            formatted.append("")
        elif stripped.startswith(("• ", "- ", "* ")):
            content = stripped[2:].lstrip()
            formatted.append(f"• {content}")
        else:
            formatted.append(f"• {stripped}")
    return formatted


def _split_long_word(
    word: str,
    font_size: float,
    max_width: float,
    primary_font: pymupdf.Font,
    fallback_font: pymupdf.Font | None,
) -> list[str]:
    """Break a word wider than max_width into chunks that fit (at least one char each)."""
    chunks: list[str] = []
    current = ""
    width = 0.0
    for ch in word:
        ch_width = _char_width(ch, font_size, primary_font, fallback_font)
        if current and width + ch_width > max_width:
            chunks.append(current)
            current, width = ch, ch_width
        else:
            current += ch
            width += ch_width
    if current:
        chunks.append(current)
    return chunks


def _wrap_line_words(
    line: str,
    font_size: float,
    max_width: float,
    primary_font: pymupdf.Font,
    fallback_font: pymupdf.Font | None,
) -> list[str]:
    """Word-wrap a single line to max_width points.

    Words wider than max_width (URLs, long identifiers, CJK text without
    spaces) are split by characters so no text is ever cut off at the page edge.
    """
    if not line.strip():
        return [""]
    wrapped: list[str] = []
    current = ""
    for word in line.split():
        if _measure_text(word, font_size, primary_font, fallback_font) <= max_width:
            pieces = [word]
        else:
            pieces = _split_long_word(word, font_size, max_width, primary_font, fallback_font)
        for piece in pieces:
            candidate = piece if not current else f"{current} {piece}"
            if (
                _measure_text(candidate, font_size, primary_font, fallback_font) <= max_width
                or not current
            ):
                current = candidate
            else:
                wrapped.append(current)
                current = piece
    if current:
        wrapped.append(current)
    return wrapped


def _draw_justified_line(
    tw: pymupdf.TextWriter,
    line: str,
    x0: float,
    y_baseline: float,
    max_width: float,
    font_size: float,
    primary_font: pymupdf.Font,
    fallback_font: pymupdf.Font | None,
) -> None:
    """Draw a line with extra space spread evenly between words."""
    words = line.split()
    if len(words) <= 1:
        _tw_append(tw, line, x0, y_baseline, font_size, primary_font, fallback_font)
        return

    words_w = sum(
        _measure_text(w, font_size, primary_font, fallback_font) for w in words
    )
    extra_space = max_width - words_w
    if extra_space <= 0 or extra_space > max_width * 0.45:
        _tw_append(tw, line, x0, y_baseline, font_size, primary_font, fallback_font)
        return

    gap_w = extra_space / (len(words) - 1)
    cursor_x = x0
    for idx, word in enumerate(words):
        cursor_x = _tw_append(
            tw, word, cursor_x, y_baseline, font_size, primary_font, fallback_font
        )
        if idx < len(words) - 1:
            cursor_x += gap_w


def _build_doc_from_text(
    text: str,
    style: TextStyle = TextStyle(),
    fallback_font: pymupdf.Font | None = None,
) -> pymupdf.Document:
    """Render text to a one-page vector PDF sized to its content."""
    clean = text.replace("\r\n", "\n").strip("\n")
    if not clean.strip():
        raise ValueError("Text content is empty.")

    font_size = max(6.0, min(48.0, float(style.font_size)))
    lines = _format_text_lines(clean, bullets=style.bullets)
    primary_font = _load_pymupdf_font(style)

    max_line_w = 0.0
    for ln in lines:
        w = _measure_text(ln if ln else " ", font_size, primary_font, fallback_font)
        if w > max_line_w:
            max_line_w = w

    pad = max(14.0, font_size * 1.6)
    line_step = font_size * 1.35
    target_col_w = min(A5_LONG * 0.72, max(120.0, max_line_w))
    page_w = target_col_w + 2 * pad
    content_w = max(40.0, page_w - 2 * pad)

    paragraphs_wrapped: list[list[str]] = []
    total_visual_lines = 0
    for ln in lines:
        wlines = _wrap_line_words(
            ln, font_size, content_w, primary_font, fallback_font
        )
        paragraphs_wrapped.append(wlines)
        total_visual_lines += len(wlines)

    page_h = max(48.0, total_visual_lines * line_step + 2 * pad + font_size * 0.5)

    doc = pymupdf.open()
    try:
        page = doc.new_page(width=page_w, height=page_h)
        tw = pymupdf.TextWriter(page.rect)
        y_cursor = pad + font_size * 1.15

        for wlines in paragraphs_wrapped:
            for idx, wline in enumerate(wlines):
                is_last_in_block = idx == len(wlines) - 1
                if not wline.strip():
                    y_cursor += line_step
                    continue

                lw = _measure_text(wline, font_size, primary_font, fallback_font)
                if style.align == "center":
                    x_pos = pad + max(0.0, (content_w - lw) / 2.0)
                    _tw_append(
                        tw, wline, x_pos, y_cursor, font_size, primary_font, fallback_font
                    )
                elif style.align == "right":
                    x_pos = pad + max(0.0, content_w - lw)
                    _tw_append(
                        tw, wline, x_pos, y_cursor, font_size, primary_font, fallback_font
                    )
                elif style.align == "justified" and not is_last_in_block:
                    _draw_justified_line(
                        tw=tw,
                        line=wline,
                        x0=pad,
                        y_baseline=y_cursor,
                        max_width=content_w,
                        font_size=font_size,
                        primary_font=primary_font,
                        fallback_font=fallback_font,
                    )
                else:
                    _tw_append(
                        tw, wline, pad, y_cursor, font_size, primary_font, fallback_font
                    )

                y_cursor += line_step

        tw.write_text(page, color=(0, 0, 0))
        return doc
    except Exception:
        doc.close()
        raise


def _open_source_from_file(
    path: str,
    style: TextStyle = TextStyle(),
    fallback_font: pymupdf.Font | None = None,
) -> SlotSource:
    """Open a PDF, image or text file as a SlotSource."""
    if not path:
        raise ValueError("File path is not specified.")
    p = Path(path)
    if not p.exists():
        raise ValueError(f"File not found:\n{path}")

    ext = p.suffix.lower()
    if ext == ".pdf":
        doc = pymupdf.open(path)
        try:
            if not doc.is_pdf:
                raise ValueError(f"File is not a valid PDF:\n{path}")
            if doc.needs_pass:
                raise ValueError(f"PDF is password-protected:\n{path}")
            if len(doc) == 0:
                raise ValueError(f"PDF has no pages:\n{path}")
            return SlotSource(kind="pdf", label=path, doc=doc, file_path=path)
        except Exception:
            doc.close()
            raise

    if ext in IMAGE_EXTS:
        qimg = QImage(path)
        if qimg.isNull():
            raise ValueError(f"Unable to load image:\n{path}")
        doc = _build_doc_from_qimage(qimg)
        return SlotSource(kind="image", label=path, doc=doc, file_path=path)

    if ext in TEXT_EXTS:
        raw = p.read_text(encoding="utf-8", errors="replace")
        doc = _build_doc_from_text(raw, style=style, fallback_font=fallback_font)
        return SlotSource(
            kind="text",
            label=path,
            doc=doc,
            raw_text=raw,
            file_path=path,
            text_style=style,
        )

    raise ValueError(f"Unsupported file format: {ext}")


def _best_single_placement(
    w: float,
    h: float,
    area_x0: float,
    area_y0: float,
    area_w: float,
    area_h: float,
    auto_rotate: bool,
) -> tuple[int, float, pymupdf.Rect]:
    """Best rotation (0/90) and centered rectangle for a single item in an area."""
    rotations = (0, 90) if auto_rotate else (0,)
    best = None
    for rot in rotations:
        ew, eh = (h, w) if rot == 90 else (w, h)
        scale = min(area_w / ew, area_h / eh)
        fw, fh = ew * scale, eh * scale
        area = fw * fh
        if best is None or area > best[0]:
            x0 = area_x0 + (area_w - fw) / 2.0
            y0 = area_y0 + (area_h - fh) / 2.0
            best = (area, rot, scale, pymupdf.Rect(x0, y0, x0 + fw, y0 + fh))
    _, rot, scale, rect = best
    return rot, scale, rect


def _fit_inside_box(
    ew: float, eh: float, box: pymupdf.Rect
) -> tuple[float, pymupdf.Rect]:
    """Scale an item to fit a box, centered; return (scale, rect)."""
    scale = min(box.width / ew, box.height / eh)
    fw = min(box.width, ew * scale)
    fh = min(box.height, eh * scale)
    x0 = box.x0 + (box.width - fw) / 2.0
    y0 = box.y0 + (box.height - fh) / 2.0
    return scale, pymupdf.Rect(x0, y0, x0 + fw, y0 + fh)


def _find_optimal_two_page_plan(
    wa: float,
    ha: float,
    wb: float,
    hb: float,
    margin: float,
    gap: float,
    page_w: float,
    page_h: float,
    auto_rotate: bool,
) -> PlacementPlan:
    """Search side-by-side and stacked layouts (and rotations) maximizing the smaller scale."""
    usable_w = page_w - 2 * margin
    usable_h = page_h - 2 * margin
    rotations = (0, 90) if auto_rotate else (0,)

    best_plan: PlacementPlan | None = None
    best_score: tuple[float, float, float] | None = None
    split_ratios = [step / 100.0 for step in range(20, 81)]

    for rot_a in rotations:
        ewa, eha = (ha, wa) if rot_a == 90 else (wa, ha)

        for rot_b in rotations:
            ewb, ehb = (hb, wb) if rot_b == 90 else (wb, hb)

            # Side-by-side layouts (items split by a vertical gap)
            avail_w = usable_w - gap
            if avail_w > 2.0:
                for r in split_ratios:
                    slot_wa = avail_w * r
                    slot_wb = avail_w * (1.0 - r)
                    box_a = pymupdf.Rect(margin, margin, margin + slot_wa, margin + usable_h)
                    box_b = pymupdf.Rect(
                        margin + slot_wa + gap,
                        margin,
                        margin + slot_wa + gap + slot_wb,
                        margin + usable_h,
                    )
                    sa, ra = _fit_inside_box(ewa, eha, box_a)
                    sb, rb = _fit_inside_box(ewb, ehb, box_b)
                    if ra.intersects(rb):
                        continue
                    area_a = ra.width * ra.height
                    area_b = rb.width * rb.height
                    total_area = area_a + area_b
                    score = (
                        round(min(sa, sb), 4),
                        round(min(area_a, area_b), 2),
                        round(total_area, 2),
                    )
                    if best_score is None or score > best_score:
                        best_score = score
                        best_plan = PlacementPlan(
                            mode="horizontal",
                            rot_a=rot_a,
                            rot_b=rot_b,
                            rect_a=ra,
                            rect_b=rb,
                            scale_a=sa,
                            scale_b=sb,
                            total_area=total_area,
                        )

            # Stacked layouts (items split by a horizontal gap)
            avail_h = usable_h - gap
            if avail_h > 2.0:
                for r in split_ratios:
                    slot_ha = avail_h * r
                    slot_hb = avail_h * (1.0 - r)
                    box_a = pymupdf.Rect(margin, margin, margin + usable_w, margin + slot_ha)
                    box_b = pymupdf.Rect(
                        margin,
                        margin + slot_ha + gap,
                        margin + usable_w,
                        margin + slot_ha + gap + slot_hb,
                    )
                    sa, ra = _fit_inside_box(ewa, eha, box_a)
                    sb, rb = _fit_inside_box(ewb, ehb, box_b)
                    if ra.intersects(rb):
                        continue
                    area_a = ra.width * ra.height
                    area_b = rb.width * rb.height
                    total_area = area_a + area_b
                    score = (
                        round(min(sa, sb), 4),
                        round(min(area_a, area_b), 2),
                        round(total_area, 2),
                    )
                    if best_score is None or score > best_score:
                        best_score = score
                        best_plan = PlacementPlan(
                            mode="vertical",
                            rot_a=rot_a,
                            rot_b=rot_b,
                            rect_a=ra,
                            rect_b=rb,
                            scale_a=sa,
                            scale_b=sb,
                            total_area=total_area,
                        )

    if best_plan is None:
        raise ValueError("No valid layout found for the current margins and gap.")
    return best_plan


def _render_normalized_pixmap(
    src_doc: pymupdf.Document, pno: int, rot: int, scale: float
) -> pymupdf.Pixmap:
    """Rasterize one page at the given scale, rotated counter-clockwise by rot."""
    tmp = pymupdf.open()
    try:
        tmp.insert_pdf(src_doc, from_page=pno, to_page=pno)
        tpage = tmp[0]
        matrix = pymupdf.Matrix(scale, scale)
        if rot:
            # Negative angle = counter-clockwise, same as show_pdf_page(rotate=...)
            matrix = matrix.prerotate(-rot)
        return tpage.get_pixmap(matrix=matrix, alpha=False)
    finally:
        tmp.close()


def _aspect_locked_rect(box: pymupdf.Rect, pix_w: int, pix_h: int) -> pymupdf.Rect:
    """Largest centered rectangle inside box with the pixmap's aspect ratio."""
    pw = max(1, pix_w)
    ph = max(1, pix_h)
    scale = min(box.width / pw, box.height / ph)
    fw = min(box.width, pw * scale)
    fh = min(box.height, ph * scale)
    x0 = box.x0 + (box.width - fw) / 2.0
    y0 = box.y0 + (box.height - fh) / 2.0
    return pymupdf.Rect(x0, y0, x0 + fw, y0 + fh)


def _insert_source_page(
    dst_page: pymupdf.Page,
    src: SlotSource,
    pno: int,
    target_rect: pymupdf.Rect,
    rot: int,
    dpi: int,
) -> None:
    # PDF and text sources stay vector
    """Draw one source page into target_rect (vector for PDF/text, raster for images)."""
    if src.kind in ("pdf", "text"):
        intrinsic_rotation = int(src.doc[pno].rotation) % 360
        normalized = pymupdf.open()
        try:
            normalized.insert_pdf(src.doc, from_page=pno, to_page=pno)
            normalized[0].set_rotation(0)
            dst_page.show_pdf_page(
                target_rect,
                normalized,
                0,
                rotate=(intrinsic_rotation + rot) % 360,
                keep_proportion=True,
            )
        finally:
            normalized.close()
        return

    # Images: render at the requested DPI, never above native pixels
    # (the helper page is 1 pt per image pixel)
    src_rect = src.doc[pno].rect
    rot_w, rot_h = (
        (src_rect.height, src_rect.width) if rot % 180 else (src_rect.width, src_rect.height)
    )
    target_scale = min(target_rect.width / rot_w, target_rect.height / rot_h) * dpi / 72.0
    scale = max(0.01, min(1.0, target_scale))
    pix = _render_normalized_pixmap(src.doc, pno, rot, scale)
    exact_rect = _aspect_locked_rect(target_rect, pix.width, pix.height)
    dst_page.insert_image(exact_rect, pixmap=pix, keep_proportion=True)


def _page_index_for(src: SlotSource | None, pair_index: int) -> int | None:
    """Page of src to use for a pair index; single-page images/texts repeat on every pair."""
    if src is None or len(src.doc) == 0:
        return None
    if pair_index < len(src.doc):
        return pair_index
    if len(src.doc) == 1 and src.kind in ("image", "text"):
        return 0
    return None


def _compose_page(
    page: pymupdf.Page,
    src_l: SlotSource | None,
    src_r: SlotSource | None,
    pair_index: int,
    margin_mm: float,
    gap_mm: float,
    sheet: PageSpec,
    auto_rotate: bool,
    dpi: int = OUTPUT_DPI,
    manual_rot_a: int = 0,
    manual_rot_b: int = 0,
) -> PlacementPlan | None:
    """Compose one page from the two sources and return the placement plan used."""
    _validate_layout(margin_mm, gap_mm, sheet)

    page_w, page_h = sheet.width_pt, sheet.height_pt
    margin = margin_mm * MM_TO_PT
    gap = gap_mm * MM_TO_PT

    idx_l = _page_index_for(src_l, pair_index)
    idx_r = _page_index_for(src_r, pair_index)

    if idx_l is None and idx_r is None:
        return None

    # Only source 1 has a page for this index
    if idx_l is not None and idx_r is None:
        assert src_l is not None
        pl = src_l.doc[idx_l]
        base_rot = manual_rot_a % 360
        base_w, base_h = float(pl.rect.width), float(pl.rect.height)
        if base_rot in (90, 270):
            base_w, base_h = base_h, base_w
        rot, scale, rect = _best_single_placement(
            base_w,
            base_h,
            margin,
            margin,
            page_w - 2 * margin,
            page_h - 2 * margin,
            auto_rotate,
        )
        total_rot = (base_rot + rot) % 360
        _insert_source_page(page, src_l, idx_l, rect, total_rot, dpi)
        return PlacementPlan(
            "single-1", total_rot, 0, rect, pymupdf.Rect(), scale, 0.0, rect.width * rect.height
        )

    # Only source 2 has a page for this index
    if idx_r is not None and idx_l is None:
        assert src_r is not None
        pr = src_r.doc[idx_r]
        base_rot = manual_rot_b % 360
        base_w, base_h = float(pr.rect.width), float(pr.rect.height)
        if base_rot in (90, 270):
            base_w, base_h = base_h, base_w
        rot, scale, rect = _best_single_placement(
            base_w,
            base_h,
            margin,
            margin,
            page_w - 2 * margin,
            page_h - 2 * margin,
            auto_rotate,
        )
        total_rot = (base_rot + rot) % 360
        _insert_source_page(page, src_r, idx_r, rect, total_rot, dpi)
        return PlacementPlan(
            "single-2", 0, total_rot, pymupdf.Rect(), rect, 0.0, scale, rect.width * rect.height
        )

    # Both sources have a page: search the best two-item layout
    assert src_l is not None and src_r is not None
    assert idx_l is not None and idx_r is not None
    pl = src_l.doc[idx_l]
    pr = src_r.doc[idx_r]
    wa, ha = float(pl.rect.width), float(pl.rect.height)
    wb, hb = float(pr.rect.width), float(pr.rect.height)
    if manual_rot_a % 180:
        wa, ha = ha, wa
    if manual_rot_b % 180:
        wb, hb = hb, wb
    plan = _find_optimal_two_page_plan(
        wa=max(1e-6, wa),
        ha=max(1e-6, ha),
        wb=max(1e-6, wb),
        hb=max(1e-6, hb),
        margin=margin,
        gap=gap,
        page_w=page_w,
        page_h=page_h,
        auto_rotate=auto_rotate,
    )
    total_a = (manual_rot_a + plan.rot_a) % 360
    total_b = (manual_rot_b + plan.rot_b) % 360
    _insert_source_page(page, src_l, idx_l, plan.rect_a, total_a, dpi)
    _insert_source_page(page, src_r, idx_r, plan.rect_b, total_b, dpi)
    return PlacementPlan(
        plan.mode,
        total_a,
        total_b,
        plan.rect_a,
        plan.rect_b,
        plan.scale_a,
        plan.scale_b,
        plan.total_area,
    )


def render_page(
    src_l: SlotSource | None,
    src_r: SlotSource | None,
    pair_index: int,
    margin_mm: float,
    gap_mm: float,
    sheet: PageSpec,
    auto_rotate: bool,
    manual_rot_a: int = 0,
    manual_rot_b: int = 0,
    dpi: int = PREVIEW_DPI,
) -> tuple[pymupdf.Document, PlacementPlan | None]:
    """Compose a single page into a temporary document (preview and printing)."""
    _validate_layout(margin_mm, gap_mm, sheet)
    doc = pymupdf.open()
    try:
        page_w, page_h = sheet.width_pt, sheet.height_pt
        page = doc.new_page(width=page_w, height=page_h)
        plan = _compose_page(
            page,
            src_l,
            src_r,
            pair_index,
            margin_mm,
            gap_mm,
            sheet,
            auto_rotate,
            dpi=dpi,
            manual_rot_a=manual_rot_a,
            manual_rot_b=manual_rot_b,
        )
        return doc, plan
    except Exception:
        doc.close()
        raise


def merge_sources(
    src_l: SlotSource | None,
    src_r: SlotSource | None,
    output_pdf: str,
    margin_mm: float = 4.0,
    gap_mm: float = 3.0,
    sheet: PageSpec = PAGE_A5_LANDSCAPE,
    auto_rotate: bool = True,
    dpi: int = OUTPUT_DPI,
    manual_rot_a: int = 0,
    manual_rot_b: int = 0,
) -> int:
    """Export all pairs to a PDF of the given sheet size; return the pages written."""
    _validate_layout(margin_mm, gap_mm, sheet)
    if not isinstance(dpi, int) or dpi < 72 or dpi > 1200:
        raise ValueError("Output DPI must be an integer between 72 and 1200.")
    _ensure_output_is_safe(src_l, src_r, output_pdf)

    output_path = Path(output_pdf).expanduser().absolute()
    output_dir = output_path.parent
    if not output_dir.exists():
        raise ValueError(f"Output directory does not exist:\n{output_dir}")

    temp_output = None
    with ExitStack() as stack:
        out = stack.enter_context(pymupdf.open())
        page_w, page_h = sheet.width_pt, sheet.height_pt
        num_pairs = max(
            len(src_l.doc) if src_l is not None else 0,
            len(src_r.doc) if src_r is not None else 0,
        )
        if num_pairs == 0:
            raise ValueError("No pages to export: load at least one source.")

        for i in range(num_pairs):
            page = out.new_page(width=page_w, height=page_h)
            _compose_page(
                page,
                src_l,
                src_r,
                i,
                margin_mm,
                gap_mm,
                sheet,
                auto_rotate,
                dpi=dpi,
                manual_rot_a=manual_rot_a,
                manual_rot_b=manual_rot_b,
            )

        # Save to a temp file first, then replace the target atomically
        fd, temp_output = tempfile.mkstemp(
            prefix=f".{output_path.stem}_",
            suffix=".pdf",
            dir=str(output_dir),
        )
        os.close(fd)
        try:
            out.save(temp_output, garbage=4, deflate=True)
        except Exception:
            try:
                os.remove(temp_output)
            except OSError:
                pass
            raise

    try:
        os.replace(temp_output, output_path)
    except Exception:
        try:
            os.remove(temp_output)
        except OSError:
            pass
        raise

    return num_pairs


def format_source_diagnostics(label: str, src: SlotSource | None) -> str:
    """Human-readable report of a source and its pages."""
    if src is None:
        return f"[{label}] No source loaded"

    lines = [
        f"[{label}] Type: {src.kind.upper()} | Origin: {src.label} | Pages: {len(src.doc)}"
    ]
    if src.kind == "text":
        lines.append(
            f"  Text style: font={src.text_style.font_name} | size={src.text_style.font_size}pt | "
            f"align={src.text_style.align} | bullets={src.text_style.bullets}"
        )
    for idx, page in enumerate(src.doc):
        lines.append(
            f"  Page {idx + 1}: rot={page.rotation} | "
            f"rect={tuple(round(v, 1) for v in page.rect)} "
            f"| crop={tuple(round(v, 1) for v in page.cropbox)} "
            f"| media={tuple(round(v, 1) for v in page.mediabox)}"
        )
    return "\n".join(lines)


def _pixmap_to_qimage(pix: pymupdf.Pixmap) -> QImage:
    """Convert a PyMuPDF RGB pixmap to a detached QImage."""
    qimg = QImage(
        pix.samples,
        pix.width,
        pix.height,
        pix.stride,
        QImage.Format.Format_RGB888,
    ).copy()  # copy: the QImage must not depend on the pixmap buffer
    if qimg.isNull():
        raise RuntimeError("Unable to create image from pixmap.")
    return qimg


class InlineTextEditorPanel(QWidget):
    """Inline text editor with font selection, bullets, justification, and font size controls."""

    def __init__(
        self,
        font_candidates: list[tuple[str, str, str | None]],
        on_changed,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_changed = on_changed

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)

        self.font_combo = QComboBox()
        for label, font_name, font_file in font_candidates:
            self.font_combo.addItem(label, (font_name, font_file))
        self.font_combo.setMinimumWidth(145)
        self.font_combo.currentIndexChanged.connect(self._emit_change)

        self.bullets_chk = QCheckBox("Bullets")
        self.bullets_chk.stateChanged.connect(self._emit_change)

        self.align_combo = QComboBox()
        self.align_combo.addItem("Left", "left")
        self.align_combo.addItem("Center", "center")
        self.align_combo.addItem("Right", "right")
        self.align_combo.addItem("Justified", "justified")
        self.align_combo.currentIndexChanged.connect(self._emit_change)

        self.size_spin = QDoubleSpinBox()
        self.size_spin.setRange(6.0, 36.0)
        self.size_spin.setDecimals(1)
        self.size_spin.setSingleStep(1.0)
        self.size_spin.setSuffix(" pt")
        self.size_spin.setValue(11.0)
        self.size_spin.valueChanged.connect(self._emit_change)

        toolbar.addWidget(QLabel("Font:"))
        toolbar.addWidget(self.font_combo)
        toolbar.addWidget(self.bullets_chk)
        toolbar.addWidget(QLabel("Align:"))
        toolbar.addWidget(self.align_combo)
        toolbar.addWidget(QLabel("Size:"))
        toolbar.addWidget(self.size_spin)
        toolbar.addStretch()

        self.editor = QPlainTextEdit()
        self.editor.setMaximumHeight(110)
        self.editor.setPlaceholderText(
            "Type or paste text directly here (supports font choice, bullets, alignment, and justification)..."
        )
        self.editor.textChanged.connect(self._emit_change)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.addLayout(toolbar)
        layout.addWidget(self.editor)

    def _emit_change(self, *_args) -> None:
        """Forward any control change to the owner callback."""
        self._on_changed()

    def current_style(self) -> TextStyle:
        """Build a TextStyle from the current control values."""
        font_data = self.font_combo.currentData()
        if isinstance(font_data, tuple) and len(font_data) == 2:
            font_name, font_file = font_data
        else:
            font_name, font_file = "helv", None
        align_val = self.align_combo.currentData() or "left"
        return TextStyle(
            font_name=str(font_name),
            font_file=str(font_file) if font_file else None,
            font_size=float(self.size_spin.value()),
            align=str(align_val),
            bullets=self.bullets_chk.isChecked(),
        )

    def set_values(self, text: str, style: TextStyle, block_signals: bool = True) -> None:
        """Load text and style into the controls, optionally without emitting changes."""
        widgets = [
            self.font_combo,
            self.bullets_chk,
            self.align_combo,
            self.size_spin,
            self.editor,
        ]
        if block_signals:
            for w in widgets:
                w.blockSignals(True)
        try:
            self.editor.setPlainText(text)
            self.bullets_chk.setChecked(style.bullets)
            idx = self.align_combo.findData(style.align)
            self.align_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.size_spin.setValue(style.font_size)

            matched_font_idx = 0
            for i in range(self.font_combo.count()):
                data = self.font_combo.itemData(i)
                if isinstance(data, tuple) and len(data) == 2:
                    fname, ffile = data
                    if ffile == style.font_file and fname == style.font_name:
                        matched_font_idx = i
                        break
                    if fname == style.font_name:
                        matched_font_idx = i
            self.font_combo.setCurrentIndex(matched_font_idx)
        finally:
            if block_signals:
                for w in widgets:
                    w.blockSignals(False)


class SheetComposerGui(QWidget):
    """Main window: pick two sources, preview the layout, export or print (A5/A4/A3/custom)."""
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"Sheet Composer {__version__} - PDF / Images / Text on A5, A4, A3 or custom sheets")
        self.resize(1120, 700)

        self._font_candidates = _discover_system_fonts()
        self._fallback_font = _find_fallback_font(self._font_candidates)

        self._src_l: SlotSource | None = None
        self._src_r: SlotSource | None = None
        self._current_pair = 0
        self._preview_pixmap: QPixmap | None = None
        self._glyph_warnings: dict[str, list[str]] = {"S1": [], "S2": []}
        self._last_input_dir = ""
        self._last_output_dir = ""

        self.left_edit = QLineEdit()
        self.right_edit = QLineEdit()
        self.out_edit = QLineEdit()
        self.left_edit.setReadOnly(True)
        self.right_edit.setReadOnly(True)
        self.left_edit.setPlaceholderText("PDF, Image, or Text...")
        self.right_edit.setPlaceholderText("PDF, Image, or Text...")

        btn_file_l = QPushButton("File...")
        btn_clip_l = QPushButton("Paste")
        btn_toggle_txt_l = QPushButton("Inline Text")
        btn_toggle_txt_l.setCheckable(True)
        btn_clear_l = QPushButton("X")
        btn_clear_l.setFixedWidth(28)

        btn_file_r = QPushButton("File...")
        btn_clip_r = QPushButton("Paste")
        btn_toggle_txt_r = QPushButton("Inline Text")
        btn_toggle_txt_r.setCheckable(True)
        btn_clear_r = QPushButton("X")
        btn_clear_r.setFixedWidth(28)

        btn_out = QPushButton("Save as...")

        self.btn_toggle_txt_l = btn_toggle_txt_l
        self.btn_toggle_txt_r = btn_toggle_txt_r

        btn_file_l.clicked.connect(lambda: self._pick_file(True))
        btn_clip_l.clicked.connect(lambda: self._paste_clipboard(True))
        btn_toggle_txt_l.toggled.connect(lambda checked: self._toggle_inline_editor(True, checked))
        btn_clear_l.clicked.connect(lambda: self._clear_source(True))

        btn_file_r.clicked.connect(lambda: self._pick_file(False))
        btn_clip_r.clicked.connect(lambda: self._paste_clipboard(False))
        btn_toggle_txt_r.toggled.connect(lambda checked: self._toggle_inline_editor(False, checked))
        btn_clear_r.clicked.connect(lambda: self._clear_source(False))

        btn_out.clicked.connect(self._pick_save)

        self.inline_l = InlineTextEditorPanel(
            self._font_candidates, lambda: self._sync_from_inline(True)
        )
        self.inline_r = InlineTextEditorPanel(
            self._font_candidates, lambda: self._sync_from_inline(False)
        )

        self.stack_l = QStackedWidget()
        self.stack_l.addWidget(QWidget())
        self.stack_l.addWidget(self.inline_l)
        self.stack_l.setCurrentIndex(0)

        self.stack_r = QStackedWidget()
        self.stack_r.addWidget(QWidget())
        self.stack_r.addWidget(self.inline_r)
        self.stack_r.setCurrentIndex(0)

        self.margin_spin = QDoubleSpinBox()
        self.margin_spin.setRange(0.0, 100.0)
        self.margin_spin.setDecimals(1)
        self.margin_spin.setSingleStep(0.5)
        self.margin_spin.setSuffix(" mm")
        self.margin_spin.setValue(4.0)
        self.margin_spin.valueChanged.connect(self._schedule_preview)

        self.gap_spin = QDoubleSpinBox()
        self.gap_spin.setRange(0.0, 100.0)
        self.gap_spin.setDecimals(1)
        self.gap_spin.setSingleStep(0.5)
        self.gap_spin.setSuffix(" mm")
        self.gap_spin.setValue(3.0)
        self.gap_spin.valueChanged.connect(self._schedule_preview)

        self.dpi_combo = QComboBox()
        self.dpi_combo.addItem("150 DPI - draft", 150)
        self.dpi_combo.addItem("300 DPI - high quality", 300)
        self.dpi_combo.addItem("600 DPI - maximum quality", 600)
        self.dpi_combo.setCurrentIndex(1)

        self.rotate_l_combo = QComboBox()
        self.rotate_r_combo = QComboBox()
        for combo in (self.rotate_l_combo, self.rotate_r_combo):
            combo.addItem("0°", 0)
            combo.addItem("90°", 90)
            combo.addItem("180°", 180)
            combo.addItem("270°", 270)
            combo.currentIndexChanged.connect(self._schedule_preview)

        # Sheet size: standard paper or custom width x height
        self.paper_combo = QComboBox()
        for paper_name, (long_mm, short_mm) in PAPER_SIZES.items():
            self.paper_combo.addItem(f"{paper_name} ({long_mm:g} x {short_mm:g} mm)", paper_name)
        self.paper_combo.addItem("Custom size...", CUSTOM_PAPER)
        self.paper_combo.currentIndexChanged.connect(self._on_paper_changed)

        self.custom_w_spin = QDoubleSpinBox()
        self.custom_h_spin = QDoubleSpinBox()
        for spin, value in ((self.custom_w_spin, 210.0), (self.custom_h_spin, 148.0)):
            spin.setRange(CUSTOM_MIN_MM, CUSTOM_MAX_MM)
            spin.setDecimals(1)
            spin.setSingleStep(1.0)
            spin.setSuffix(" mm")
            spin.setValue(value)
            spin.valueChanged.connect(self._on_custom_size_changed)
        self.custom_row = QWidget()
        custom_layout = QHBoxLayout(self.custom_row)
        custom_layout.setContentsMargins(0, 0, 0, 0)
        custom_layout.addWidget(QLabel("Width:"))
        custom_layout.addWidget(self.custom_w_spin)
        custom_layout.addWidget(QLabel("Height:"))
        custom_layout.addWidget(self.custom_h_spin)
        custom_layout.addStretch()

        self.landscape_chk = QCheckBox("Landscape (long side horizontal)")
        self.landscape_chk.setChecked(True)
        self.landscape_chk.stateChanged.connect(self._schedule_preview)

        self.autorotate_chk = QCheckBox("Autonomous rotation and layout for max space")
        self.autorotate_chk.setChecked(True)
        self.autorotate_chk.stateChanged.connect(self._schedule_preview)

        self.dims_chk = QCheckBox("Show source sizes (mm) on preview")
        self.dims_chk.setChecked(True)
        self.dims_chk.stateChanged.connect(self._schedule_preview)

        self.plan_info = QLabel("Layout: -")
        self.plan_info.setStyleSheet("color: #444;")
        self.plan_info.setWordWrap(True)

        btn_diag = QPushButton("Source Diagnostics")
        btn_diag.clicked.connect(self._show_diagnostics)

        self.btn_run = QPushButton("Save PDF")
        self.btn_run.clicked.connect(self._run_merge)

        self.btn_print = QPushButton("Print...")
        self.btn_print.clicked.connect(self._print_job)

        form = QFormLayout()
        self._form = form
        form.addRow(
            "Source 1:",
            self._row(self.left_edit, btn_file_l, btn_clip_l, btn_toggle_txt_l, btn_clear_l),
        )
        form.addRow("", self.stack_l)
        form.addRow(
            "Source 2:",
            self._row(self.right_edit, btn_file_r, btn_clip_r, btn_toggle_txt_r, btn_clear_r),
        )
        form.addRow("", self.stack_r)
        form.addRow("Output file:", self._row(self.out_edit, btn_out))
        form.addRow("Outer margin:", self.margin_spin)
        form.addRow("Gap between items:", self.gap_spin)
        form.addRow("Source 1 rotation:", self.rotate_l_combo)
        form.addRow("Source 2 rotation:", self.rotate_r_combo)
        form.addRow("Output quality:", self.dpi_combo)
        form.addRow("Sheet size:", self.paper_combo)
        form.addRow("Custom size:", self.custom_row)
        form.addRow("Orientation:", self.landscape_chk)
        form.addRow("Optimization:", self.autorotate_chk)
        form.addRow("Preview:", self.dims_chk)
        form.addRow("Auto selection:", self.plan_info)

        action_row = QHBoxLayout()
        action_row.addWidget(btn_diag)
        action_row.addStretch()
        action_row.addWidget(self.btn_print)
        action_row.addWidget(self.btn_run)

        left_panel = QVBoxLayout()
        left_panel.addLayout(form)
        left_panel.addStretch()
        left_panel.addLayout(action_row)

        self.preview_label = QLabel("Load or paste a source for live preview")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setFrameShape(QFrame.Shape.Box)
        self.preview_label.setMinimumSize(460, 340)
        self.preview_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )

        self.btn_prev = QPushButton("< Previous")
        self.btn_next = QPushButton("Next >")
        self.page_info = QLabel("Page 0 / 0")
        self.page_info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.btn_prev.clicked.connect(self._prev_page)
        self.btn_next.clicked.connect(self._next_page)

        nav_row = QHBoxLayout()
        nav_row.addWidget(self.btn_prev)
        nav_row.addWidget(self.page_info, stretch=1)
        nav_row.addWidget(self.btn_next)

        right_panel = QVBoxLayout()
        right_panel.addWidget(self.preview_label, stretch=1)
        right_panel.addLayout(nav_row)

        root = QHBoxLayout()
        root.addLayout(left_panel, stretch=1)
        root.addLayout(right_panel, stretch=1)
        self.setLayout(root)

        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(PREVIEW_DEBOUNCE_MS)
        self._preview_timer.timeout.connect(self._update_preview)

        self._on_paper_changed()
        self._load_settings()
        self._sync_nav_buttons()

    @staticmethod
    def _row(line_edit: QLineEdit, *buttons: QPushButton) -> QWidget:
        """Build a horizontal row: a line edit followed by buttons."""
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(line_edit)
        for btn in buttons:
            layout.addWidget(btn)
        return widget

    def _update_glyph_warning(self, is_first: bool, raw_text: str, style: TextStyle) -> None:
        """Refresh the missing-glyph list for a slot."""
        slot_key = "S1" if is_first else "S2"
        try:
            primary = _load_pymupdf_font(style)
        except Exception:
            self._glyph_warnings[slot_key] = []
            return
        self._glyph_warnings[slot_key] = _find_missing_glyphs(
            raw_text, primary, self._fallback_font
        )

    def _toggle_inline_editor(self, is_first: bool, checked: bool) -> None:
        """Show or hide the inline text editor of a slot."""
        stack = self.stack_l if is_first else self.stack_r
        panel = self.inline_l if is_first else self.inline_r
        current_src = self._src_l if is_first else self._src_r

        if checked:
            if current_src and current_src.kind == "text":
                panel.set_values(current_src.raw_text, current_src.text_style)
            stack.setCurrentIndex(1)
            panel.editor.setFocus()
            if panel.editor.toPlainText().strip():
                self._sync_from_inline(is_first)
        else:
            stack.setCurrentIndex(0)

    def _sync_from_inline(self, is_first: bool) -> None:
        """Rebuild the text source of a slot from the inline editor / current style."""
        panel = self.inline_l if is_first else self.inline_r
        toggle_btn = self.btn_toggle_txt_l if is_first else self.btn_toggle_txt_r
        current_src = self._src_l if is_first else self._src_r
        style = panel.current_style()

        if toggle_btn.isChecked():
            raw = panel.editor.toPlainText()
            if not raw.strip():
                self._glyph_warnings["S1" if is_first else "S2"] = []
                if current_src and current_src.kind == "text":
                    self._clear_source(is_first)
                return

            try:
                doc = _build_doc_from_text(
                    raw, style=style, fallback_font=self._fallback_font
                )
            except Exception as exc:
                self.plan_info.setText(f"Text render error: {exc}")
                return

            self._update_glyph_warning(is_first, raw, style)
            first_line = raw.strip().splitlines()[0][:36]
            src = SlotSource(
                kind="text",
                label=f"[Inline Text: {first_line}]",
                doc=doc,
                raw_text=raw,
                text_style=style,
            )
            self._set_slot_source(is_first, src, keep_inline_open=True)
            return

        if current_src and current_src.kind == "text" and current_src.raw_text.strip():
            try:
                doc = _build_doc_from_text(
                    current_src.raw_text,
                    style=style,
                    fallback_font=self._fallback_font,
                )
            except Exception as exc:
                self.plan_info.setText(f"Text render error: {exc}")
                return
            self._update_glyph_warning(is_first, current_src.raw_text, style)
            updated = SlotSource(
                kind="text",
                label=current_src.label,
                doc=doc,
                raw_text=current_src.raw_text,
                file_path=current_src.file_path,
                text_style=style,
            )
            self._set_slot_source(is_first, updated, keep_inline_open=False)

    def _set_slot_source(
        self, is_first: bool, new_src: SlotSource, keep_inline_open: bool = False
    ) -> None:
        """Replace the source of a slot and refresh defaults and preview."""
        if is_first:
            if self._src_l is not None:
                self._src_l.close()
            self._src_l = new_src
            self.left_edit.setText(new_src.label)
            if not keep_inline_open:
                self.btn_toggle_txt_l.blockSignals(True)
                self.btn_toggle_txt_l.setChecked(False)
                self.btn_toggle_txt_l.blockSignals(False)
                self.stack_l.setCurrentIndex(0)
        else:
            if self._src_r is not None:
                self._src_r.close()
            self._src_r = new_src
            self.right_edit.setText(new_src.label)
            if not keep_inline_open:
                self.btn_toggle_txt_r.blockSignals(True)
                self.btn_toggle_txt_r.setChecked(False)
                self.btn_toggle_txt_r.blockSignals(False)
                self.stack_r.setCurrentIndex(0)

        if not self.out_edit.text().strip():
            if new_src.file_path:
                base = str(Path(new_src.file_path).with_suffix(""))
                self.out_edit.setText(f"{base}_{sheet_tag(self._current_sheet())}.pdf")
            else:
                desktop = Path.home() / "Desktop"
                folder = desktop if desktop.exists() else Path.home()
                if self._last_output_dir and Path(self._last_output_dir).is_dir():
                    folder = Path(self._last_output_dir)
                self.out_edit.setText(str(folder / f"merged_{sheet_tag(self._current_sheet())}.pdf"))

        self._current_pair = 0
        self._schedule_preview()

    def _close_sources(self) -> None:
        """Close both sources."""
        if self._src_l is not None:
            self._src_l.close()
            self._src_l = None
        if self._src_r is not None:
            self._src_r.close()
            self._src_r = None

    def _clear_source(self, is_first: bool) -> None:
        """Remove the source of a slot and clear its inline editor."""
        if is_first:
            self._glyph_warnings["S1"] = []
            if self._src_l is not None:
                self._src_l.close()
                self._src_l = None
            self.left_edit.clear()
            self.inline_l.editor.blockSignals(True)
            self.inline_l.editor.clear()
            self.inline_l.editor.blockSignals(False)
        else:
            self._glyph_warnings["S2"] = []
            if self._src_r is not None:
                self._src_r.close()
                self._src_r = None
            self.right_edit.clear()
            self.inline_r.editor.blockSignals(True)
            self.inline_r.editor.clear()
            self.inline_r.editor.blockSignals(False)

        self._current_pair = 0
        self._update_preview()

    def _current_sheet(self) -> PageSpec:
        """Sheet size selected in the controls."""
        return make_page_spec(
            str(self.paper_combo.currentData()),
            self.landscape_chk.isChecked(),
            self.custom_w_spin.value(),
            self.custom_h_spin.value(),
        )

    def _on_paper_changed(self, *_args) -> None:
        """Show custom size fields only for custom sheets; orientation is fixed there."""
        custom = self.paper_combo.currentData() == CUSTOM_PAPER
        self._form.setRowVisible(self.custom_row, custom)
        self.landscape_chk.setEnabled(not custom)
        # The layout minimum height changes with the row: grow the window if needed
        QTimer.singleShot(0, self._grow_to_fit)
        self._update_output_suffix()
        self._schedule_preview()

    def _on_custom_size_changed(self, *_args) -> None:
        """Custom width/height edited: refresh the output name and the preview."""
        self._update_output_suffix()
        self._schedule_preview()

    def _update_output_suffix(self) -> None:
        """Keep the sheet suffix of the output name in sync (e.g. _A4, _250x400mm).

        Only names that already end with a sheet suffix are touched, so a file
        name typed by the user without suffix is never modified.
        """
        text = self.out_edit.text().strip()
        if not text.lower().endswith(".pdf"):
            return
        stem = text[:-4]
        if not SHEET_SUFFIX_RE.search(stem):
            return
        new_text = f"{SHEET_SUFFIX_RE.sub('', stem)}_{sheet_tag(self._current_sheet())}.pdf"
        if new_text != text:
            self.out_edit.setText(new_text)

    def _grow_to_fit(self) -> None:
        """Enlarge the window when the layout minimum size exceeds the current size."""
        hint = self.minimumSizeHint()
        new_w = max(self.width(), hint.width())
        new_h = max(self.height(), hint.height())
        if (new_w, new_h) != (self.width(), self.height()):
            self.resize(new_w, new_h)

    def _load_settings(self) -> None:
        """Restore the previous session settings (never raises)."""
        try:
            st = open_settings()
            idx = self.paper_combo.findData(_setting(st, "sheet/paper", "A5", str))
            self.paper_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.custom_w_spin.setValue(_setting(st, "sheet/custom_w", 210.0, float))
            self.custom_h_spin.setValue(_setting(st, "sheet/custom_h", 148.0, float))
            self.landscape_chk.setChecked(_setting(st, "sheet/landscape", True, bool))
            self.margin_spin.setValue(_setting(st, "layout/margin", 4.0, float))
            self.gap_spin.setValue(_setting(st, "layout/gap", 3.0, float))
            self.autorotate_chk.setChecked(_setting(st, "layout/auto_rotate", True, bool))
            self.dims_chk.setChecked(_setting(st, "view/show_dims", True, bool))
            for combo, key, default in (
                (self.rotate_l_combo, "layout/rot_s1", 0),
                (self.rotate_r_combo, "layout/rot_s2", 0),
                (self.dpi_combo, "output/dpi", 300),
            ):
                i = combo.findData(_setting(st, key, default, int))
                if i >= 0:
                    combo.setCurrentIndex(i)
            self._last_input_dir = _setting(st, "files/last_input_dir", "", str)
            self._last_output_dir = _setting(st, "files/last_output_dir", "", str)

            for key, panel in (("text_s1", self.inline_l), ("text_s2", self.inline_r)):
                style = TextStyle(
                    font_name=_setting(st, f"{key}/font_name", "helv", str),
                    font_file=_setting(st, f"{key}/font_file", "", str) or None,
                    font_size=_setting(st, f"{key}/font_size", 11.0, float),
                    align=_setting(st, f"{key}/align", "left", str),
                    bullets=_setting(st, f"{key}/bullets", False, bool),
                )
                panel.set_values(panel.editor.toPlainText(), style)

            geometry = st.value("window/geometry")
            if geometry:
                self.restoreGeometry(geometry)
        except Exception:
            # Corrupt settings must never prevent the app from starting
            log.warning("Could not restore settings", exc_info=True)
        self._on_paper_changed()

    def _save_settings(self) -> None:
        """Persist the current settings (never raises)."""
        try:
            st = open_settings()
            st.setValue("sheet/paper", str(self.paper_combo.currentData()))
            st.setValue("sheet/custom_w", self.custom_w_spin.value())
            st.setValue("sheet/custom_h", self.custom_h_spin.value())
            st.setValue("sheet/landscape", self.landscape_chk.isChecked())
            st.setValue("layout/margin", self.margin_spin.value())
            st.setValue("layout/gap", self.gap_spin.value())
            st.setValue("layout/auto_rotate", self.autorotate_chk.isChecked())
            st.setValue("layout/rot_s1", int(self.rotate_l_combo.currentData()))
            st.setValue("layout/rot_s2", int(self.rotate_r_combo.currentData()))
            st.setValue("output/dpi", int(self.dpi_combo.currentData()))
            st.setValue("view/show_dims", self.dims_chk.isChecked())
            st.setValue("files/last_input_dir", self._last_input_dir)
            st.setValue("files/last_output_dir", self._last_output_dir)
            for key, panel in (("text_s1", self.inline_l), ("text_s2", self.inline_r)):
                style = panel.current_style()
                st.setValue(f"{key}/font_name", style.font_name)
                st.setValue(f"{key}/font_file", style.font_file or "")
                st.setValue(f"{key}/font_size", style.font_size)
                st.setValue(f"{key}/align", style.align)
                st.setValue(f"{key}/bullets", style.bullets)
            st.setValue("window/geometry", self.saveGeometry())
            st.sync()
        except Exception:
            log.warning("Could not save settings", exc_info=True)

    def closeEvent(self, event) -> None:
        """Save settings, stop timers and release documents on exit."""
        self._save_settings()
        self._preview_timer.stop()
        self._close_sources()
        super().closeEvent(event)

    def _schedule_preview(self, *_args) -> None:
        """Debounced preview refresh."""
        self._preview_timer.start()

    def _pick_file(self, is_first: bool) -> None:
        """Choose a file for a slot."""
        title = "Select file for Source 1" if is_first else "Select file for Source 2"
        filt = (
            "All supported (*.pdf *.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp *.txt *.md *.csv *.log);;"
            "PDF files (*.pdf);;"
            "Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp);;"
            "Text files (*.txt *.md *.csv *.log)"
        )
        path, _ = QFileDialog.getOpenFileName(self, title, self._last_input_dir, filt)
        if not path:
            return
        self._last_input_dir = str(Path(path).parent)

        panel = self.inline_l if is_first else self.inline_r
        style = panel.current_style()
        try:
            src = _open_source_from_file(
                path, style=style, fallback_font=self._fallback_font
            )
        except Exception as exc:
            QMessageBox.critical(self, "Open Error", str(exc))
            return

        if src.kind == "text":
            self._update_glyph_warning(is_first, src.raw_text, style)
        else:
            self._glyph_warnings["S1" if is_first else "S2"] = []

        self._set_slot_source(is_first, src)

    def _paste_clipboard(self, is_first: bool) -> None:
        """Load a slot from the clipboard (image, file URL or text)."""
        cb = QApplication.clipboard()
        mime = cb.mimeData()
        panel = self.inline_l if is_first else self.inline_r
        style = panel.current_style()

        try:
            if mime is not None and mime.hasImage():
                qimg = cb.image()
                if qimg.isNull():
                    pm = cb.pixmap()
                    if not pm.isNull():
                        qimg = pm.toImage()
                if not qimg.isNull():
                    doc = _build_doc_from_qimage(qimg)
                    label = f"[Clipboard Image {qimg.width()}x{qimg.height()}]"
                    self._glyph_warnings["S1" if is_first else "S2"] = []
                    self._set_slot_source(
                        is_first, SlotSource(kind="image", label=label, doc=doc)
                    )
                    return

            if mime is not None and mime.hasUrls():
                urls = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
                if urls:
                    src = _open_source_from_file(
                        urls[0], style=style, fallback_font=self._fallback_font
                    )
                    if src.kind == "text":
                        self._update_glyph_warning(is_first, src.raw_text, style)
                    else:
                        self._glyph_warnings["S1" if is_first else "S2"] = []
                    self._set_slot_source(is_first, src)
                    return

            txt = cb.text()
            if txt and txt.strip():
                doc = _build_doc_from_text(
                    txt, style=style, fallback_font=self._fallback_font
                )
                first_line = txt.strip().splitlines()[0][:36]
                label = f"[Clipboard Text: {first_line}]"
                self._update_glyph_warning(is_first, txt, style)
                self._set_slot_source(
                    is_first,
                    SlotSource(
                        kind="text",
                        label=label,
                        doc=doc,
                        raw_text=txt,
                        text_style=style,
                    ),
                )
                return

            QMessageBox.information(
                self, "Clipboard Empty", "No image or text found in the clipboard."
            )
        except Exception as exc:
            QMessageBox.critical(self, "Clipboard Error", str(exc))

    def _pick_save(self) -> None:
        """Choose the output PDF path."""
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save merged PDF",
            self.out_edit.text()
            or str(Path(self._last_output_dir) / f"merged_{sheet_tag(self._current_sheet())}.pdf"),
            "PDF files (*.pdf)",
        )
        if path:
            if not path.lower().endswith(".pdf"):
                path += ".pdf"
            self._last_output_dir = str(Path(path).parent)
            self.out_edit.setText(path)

    def _show_diagnostics(self) -> None:
        """Show diagnostics for both sources."""
        msg = (
            format_source_diagnostics("SOURCE 1", self._src_l)
            + "\n\n"
            + format_source_diagnostics("SOURCE 2", self._src_r)
        )
        QMessageBox.information(self, "Source Diagnostics", msg)

    def _total_pairs(self) -> int:
        """Number of output pages = max pages across the two sources."""
        n_l = len(self._src_l.doc) if self._src_l is not None else 0
        n_r = len(self._src_r.doc) if self._src_r is not None else 0
        return max(n_l, n_r)

    def _sync_nav_buttons(self) -> None:
        """Update page counter and enable/disable navigation and print buttons."""
        total = self._total_pairs()
        self.btn_print.setEnabled(total > 0)
        if total == 0:
            self.page_info.setText("Page 0 / 0")
            self.btn_prev.setEnabled(False)
            self.btn_next.setEnabled(False)
        else:
            self._current_pair = min(max(0, self._current_pair), total - 1)
            self.page_info.setText(f"Page {self._current_pair + 1} / {total}")
            self.btn_prev.setEnabled(self._current_pair > 0)
            self.btn_next.setEnabled(self._current_pair < total - 1)

    def _prev_page(self) -> None:
        """Go to the previous preview page."""
        if self._current_pair > 0:
            self._current_pair -= 1
            self._update_preview()

    def _next_page(self) -> None:
        """Go to the next preview page."""
        if self._current_pair < self._total_pairs() - 1:
            self._current_pair += 1
            self._update_preview()

    def _format_missing_glyph_note(self) -> str:
        """Summary of missing glyphs for the preview info label."""
        parts: list[str] = []
        for slot_key in ("S1", "S2"):
            chars = self._glyph_warnings.get(slot_key) or []
            if chars:
                shown = " ".join(f"{c} (U+{ord(c):04X})" for c in chars[:8])
                extra = f" (+{len(chars) - 8})" if len(chars) > 8 else ""
                parts.append(f"{slot_key} missing glyphs: {shown}{extra}")
        return " | ".join(parts)

    def _update_preview(self) -> None:
        """Render the current page and show it with layout guides."""
        total = self._total_pairs()
        if total == 0:
            self._preview_pixmap = None
            self.preview_label.setPixmap(QPixmap())
            self.preview_label.setText("Load or paste a source for live preview")
            self.plan_info.setText("Layout: -")
            self._sync_nav_buttons()
            return

        self._sync_nav_buttons()
        tmp_page = None

        try:
            tmp_page, plan = render_page(
                self._src_l,
                self._src_r,
                self._current_pair,
                self.margin_spin.value(),
                self.gap_spin.value(),
                self._current_sheet(),
                self.autorotate_chk.isChecked(),
                manual_rot_a=int(self.rotate_l_combo.currentData()),
                manual_rot_b=int(self.rotate_r_combo.currentData()),
            )
            info_parts: list[str] = []
            if plan is not None:
                info_parts.append(
                    f"{plan.mode} | rot S1={plan.rot_a}° ({plan.scale_a:.2f}x), "
                    f"rot S2={plan.rot_b}° ({plan.scale_b:.2f}x)"
                )
                items = self._placed_items_mm(plan)
                info_parts.append(
                    " | ".join(f"{label} {w:.1f} x {h:.1f} mm" for label, _r, w, h, _s in items)
                )
            warn_note = self._format_missing_glyph_note()
            if warn_note:
                info_parts.append(warn_note)
            self.plan_info.setText(" | ".join(info_parts) if info_parts else "Layout: -")

            qimg = _pixmap_to_qimage(tmp_page[0].get_pixmap(dpi=PREVIEW_DPI, alpha=False))
            self._preview_pixmap = QPixmap.fromImage(qimg)

            # Layout guides: green dashed = outer margin, blue dotted = center gap
            painter = QPainter(self._preview_pixmap)
            pen = QPen(Qt.GlobalColor.darkGreen)
            pen.setStyle(Qt.PenStyle.DashLine)
            pen.setWidth(max(1, round(self._preview_pixmap.width() / 700)))
            painter.setPen(pen)
            pw, ph = self._preview_pixmap.width(), self._preview_pixmap.height()
            sheet = self._current_sheet()
            page_w_mm, page_h_mm = sheet.width_mm, sheet.height_mm
            page_w_pt, page_h_pt = sheet.width_pt, sheet.height_pt
            mx = self.margin_spin.value() / page_w_mm * pw
            my = self.margin_spin.value() / page_h_mm * ph
            painter.drawRect(round(mx), round(my), round(pw - 2 * mx), round(ph - 2 * my))
            if plan is not None and plan.mode in ("horizontal", "vertical"):
                painter.setPen(
                    QPen(
                        Qt.GlobalColor.darkBlue,
                        max(1, round(pw / 900)),
                        Qt.PenStyle.DotLine,
                    )
                )
                if plan.mode == "horizontal":
                    gx_pt = (plan.rect_a.x1 + plan.rect_b.x0) / 2.0
                    gx = gx_pt / page_w_pt * pw
                    painter.drawLine(round(gx), round(my), round(gx), round(ph - my))
                else:
                    gy_pt = (plan.rect_a.y1 + plan.rect_b.y0) / 2.0
                    gy = gy_pt / page_h_pt * ph
                    painter.drawLine(round(mx), round(gy), round(pw - mx), round(gy))
            if plan is not None and self.dims_chk.isChecked():
                self._draw_dimension_labels(
                    painter, self._placed_items_mm(plan), pw, ph, page_w_pt, page_h_pt
                )
            painter.end()
            self._fit_preview()
        except Exception as exc:
            self._preview_pixmap = None
            self.preview_label.setPixmap(QPixmap())
            self.preview_label.setText(f"Preview Error:\n{exc}")
            self.plan_info.setText("Layout: error")
        finally:
            if tmp_page is not None:
                tmp_page.close()

        self._sync_nav_buttons()

    @staticmethod
    def _placed_items_mm(
        plan: PlacementPlan,
    ) -> list[tuple[str, pymupdf.Rect, float, float, float]]:
        """Return (label, rect, width_mm, height_mm, scale) for each placed source."""
        items = []
        for label, rect, scale in (
            ("S1", plan.rect_a, plan.scale_a),
            ("S2", plan.rect_b, plan.scale_b),
        ):
            if rect.is_empty:  # unused slot
                continue
            items.append((label, rect, rect.width / MM_TO_PT, rect.height / MM_TO_PT, scale))
        return items

    @staticmethod
    def _draw_dimension_labels(
        painter: QPainter,
        items: list[tuple[str, pymupdf.Rect, float, float, float]],
        pw: int,
        ph: int,
        page_w_pt: float,
        page_h_pt: float,
    ) -> None:
        """Outline each placed source and label it with its printed size in mm."""
        sx, sy = pw / page_w_pt, ph / page_h_pt
        font = QFont()
        font.setPixelSize(max(10, round(pw / 60)))
        font.setBold(True)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        outline = QPen(QColor(220, 38, 38), max(1, round(pw / 900)), Qt.PenStyle.DashDotLine)

        for label, rect, w_mm, h_mm, scale in items:
            x0, y0 = rect.x0 * sx, rect.y0 * sy
            painter.setPen(outline)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(x0, y0, rect.width * sx, rect.height * sy))

            # One line if it fits inside the item, otherwise stack it on three lines
            size_txt = f"{w_mm:.1f} x {h_mm:.1f} mm"
            scale_txt = f"{scale * 100:.0f}%"
            lines = [f"{label}: {size_txt} ({scale_txt})"]
            if metrics.horizontalAdvance(lines[0]) + 20 > rect.width * sx:
                lines = [label, size_txt, scale_txt]
            text = "\n".join(lines)
            box_w = max(metrics.horizontalAdvance(line) for line in lines) + 12
            box_h = metrics.height() * len(lines) + 6
            # Keep the label inside the preview image
            bx = max(2.0, min(x0 + 4, pw - box_w - 2))
            by = max(2.0, min(y0 + 4, ph - box_h - 2))
            box = QRectF(bx, by, box_w, box_h)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 225))
            painter.drawRoundedRect(box, 4, 4)
            painter.setPen(QColor(185, 28, 28))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        painter.setBrush(Qt.BrushStyle.NoBrush)

    def _fit_preview(self) -> None:
        """Scale the cached preview pixmap to the label size."""
        if self._preview_pixmap is None or self._preview_pixmap.isNull():
            return
        target_w = max(1, self.preview_label.width() - 12)
        target_h = max(1, self.preview_label.height() - 12)
        scaled = self._preview_pixmap.scaled(
            target_w,
            target_h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.preview_label.setPixmap(scaled)

    def resizeEvent(self, event) -> None:
        """Keep the preview fitted on resize."""
        super().resizeEvent(event)
        self._fit_preview()  # rescale the cached pixmap only, no re-render

    def _run_merge(self) -> None:
        """Validate inputs, confirm and export the PDF."""
        out_p = self.out_edit.text().strip()

        if self._src_l is None and self._src_r is None:
            QMessageBox.warning(
                self,
                "Missing Sources",
                "Set at least one source (from file, clipboard, or inline text).",
            )
            return

        if not out_p:
            QMessageBox.warning(
                self,
                "Missing Output File",
                "Choose a destination path for the output PDF.",
            )
            return

        dpi = int(self.dpi_combo.currentData())
        page_count = self._total_pairs()
        sheet = self._current_sheet()
        sheet_desc = (
            f"{sheet.name} {sheet.width_mm:g} x {sheet.height_mm:g} mm "
            f"({'landscape' if sheet.is_landscape else 'portrait'})"
        )
        vector_count = sum(
            1 for src in (self._src_l, self._src_r) if src and src.kind in ("pdf", "text")
        )
        px_w = round(sheet.width_mm / 25.4 * dpi)
        px_h = round(sheet.height_mm / 25.4 * dpi)
        raw_mb = px_w * px_h * 3 * page_count / (1024 * 1024)
        estimate = (
            f"Full-page raster size: about {px_w} x {px_h} px per page; "
            f"uncompressed RGB equivalent for {page_count} page(s): {raw_mb:.1f} MB. "
            "The final PDF is usually much smaller thanks to compression."
        )
        if vector_count:
            estimate += " PDF and text sources stay vector; only images are resampled."
        summary = (
            f"Pages: {page_count}\nSheet: {sheet_desc}\nImage resolution: {dpi} DPI\n"
            f"Margin: {self.margin_spin.value():.1f} mm\nCenter gap: {self.gap_spin.value():.1f} mm\n"
            f"Manual rotation S1/S2: {self.rotate_l_combo.currentData()}° / {self.rotate_r_combo.currentData()}°\n"
            f"Vector sources: {'yes' if vector_count else 'no'}\n{estimate}\n\nProceed with saving?"
        )
        if (
            QMessageBox.question(
                self,
                "Confirm Export",
                summary,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return

        self._preview_timer.stop()
        self.btn_run.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            pages_count = merge_sources(
                src_l=self._src_l,
                src_r=self._src_r,
                output_pdf=out_p,
                margin_mm=self.margin_spin.value(),
                gap_mm=self.gap_spin.value(),
                sheet=self._current_sheet(),
                auto_rotate=self.autorotate_chk.isChecked(),
                dpi=dpi,
                manual_rot_a=int(self.rotate_l_combo.currentData()),
                manual_rot_b=int(self.rotate_r_combo.currentData()),
            )
            QMessageBox.information(
                self,
                "Done",
                f"Created '{out_p}' with {pages_count} page(s).",
            )
        except Exception as exc:
            QMessageBox.critical(self, "Error", f"Operation failed:\n{exc}")
        finally:
            QApplication.restoreOverrideCursor()
            self.btn_run.setEnabled(True)

    def _print_job(self) -> None:
        """Open the print dialog and print the selected page range."""
        total = self._total_pairs()
        if total == 0:
            QMessageBox.warning(self, "Nothing to Print", "Load at least one source first.")
            return

        # Configure the printer for a full-bleed sheet: our own margins
        # are already part of the composed page, so Qt margins are zero.
        sheet = self._current_sheet()
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setPageSize(self._qt_page_size(sheet))
        printer.setPageOrientation(
            QPageLayout.Orientation.Landscape
            if sheet.is_landscape
            else QPageLayout.Orientation.Portrait
        )
        printer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
        printer.setFullPage(True)

        dialog = QPrintDialog(printer, self)
        dialog.setWindowTitle(f"Print {sheet.name} pages")
        dialog.setOption(QAbstractPrintDialog.PrintDialogOption.PrintPageRange, True)
        dialog.setMinMax(1, total)
        if not dialog.exec():  # 0 = rejected
            return

        first, last = 0, total - 1
        if printer.printRange() == QPrinter.PrintRange.PageRange:
            first = max(0, printer.fromPage() - 1)
            last = min(total - 1, printer.toPage() - 1)

        # If the driver cannot print multiple copies itself, loop here
        copies = 1 if printer.supportsMultipleCopies() else max(1, printer.copyCount())

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self._print_pages(printer, first, last, copies)
        except Exception as exc:
            QMessageBox.critical(self, "Print Error", f"Printing failed:\n{exc}")
        finally:
            QApplication.restoreOverrideCursor()

    @staticmethod
    def _qt_page_size(sheet: PageSpec) -> QPageSize:
        """QPageSize for a sheet (portrait-based; orientation is set separately)."""
        standard = {
            "A5": QPageSize.PageSizeId.A5,
            "A4": QPageSize.PageSizeId.A4,
            "A3": QPageSize.PageSizeId.A3,
        }
        if sheet.name in standard:
            return QPageSize(standard[sheet.name])
        short_mm, long_mm = sorted((sheet.width_mm, sheet.height_mm))
        return QPageSize(
            QSizeF(short_mm, long_mm),
            QPageSize.Unit.Millimeter,
            f"Custom {short_mm:g} x {long_mm:g} mm",
        )

    def _print_pages(self, printer: QPrinter, first: int, last: int, copies: int = 1) -> None:
        """Render pages first..last (0-based, inclusive) and send them to the printer."""
        sheet = self._current_sheet()
        dpi = int(self.dpi_combo.currentData())
        # Large sheets: lower the raster DPI so one page stays under MAX_PRINT_PIXELS
        pixels = (sheet.width_mm / 25.4 * dpi) * (sheet.height_mm / 25.4 * dpi)
        if pixels > MAX_PRINT_PIXELS:
            dpi = max(72, int(dpi * math.sqrt(MAX_PRINT_PIXELS / pixels)))
        painter = QPainter()
        if not painter.begin(printer):
            raise RuntimeError("Unable to start the print job.")

        try:
            paper = printer.paperRect(QPrinter.Unit.DevicePixel)
            target = QRectF(0, 0, paper.width(), paper.height())
            is_first_sheet = True
            for _copy in range(copies):
                for idx in range(first, last + 1):
                    page_doc, _plan = render_page(
                        self._src_l,
                        self._src_r,
                        idx,
                        self.margin_spin.value(),
                        self.gap_spin.value(),
                        self._current_sheet(),
                        self.autorotate_chk.isChecked(),
                        manual_rot_a=int(self.rotate_l_combo.currentData()),
                        manual_rot_b=int(self.rotate_r_combo.currentData()),
                        dpi=dpi,
                    )
                    try:
                        qimg = _pixmap_to_qimage(page_doc[0].get_pixmap(dpi=dpi, alpha=False))
                    finally:
                        page_doc.close()

                    if not is_first_sheet:
                        printer.newPage()
                    is_first_sheet = False
                    self._paint_fitted(painter, target, qimg)
        finally:
            painter.end()

    @staticmethod
    def _paint_fitted(painter: QPainter, target: QRectF, qimg: QImage) -> None:
        """Draw qimg centered in target, keeping aspect ratio (rotated if orientations differ)."""
        if (target.width() > target.height()) != (qimg.width() > qimg.height()):
            qimg = qimg.transformed(QTransform().rotate(90))
        size = qimg.size().scaled(target.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio)
        x = target.x() + (target.width() - size.width()) / 2.0
        y = target.y() + (target.height() - size.height()) / 2.0
        painter.drawImage(QRectF(x, y, size.width(), size.height()), qimg)


if __name__ == "__main__":
    setup_logging()
    app = QApplication(sys.argv)
    win = SheetComposerGui()
    win.show()
    sys.exit(app.exec())