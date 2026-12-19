<p align="center">
  <img src="assets/sheet_composer.png" alt="Sheet Composer icon" width="120">
</p>

<h1 align="center">Sheet Composer</h1>

<p align="center">
  Place two PDFs, images or text blocks on a single <b>A5, A4, A3 or custom-size</b> sheet.<br>
  Live preview, automatic best-fit layout, PDF export and printing. Windows desktop app.
</p>

<p align="center">
  <img src="docs/screenshot.png" alt="Sheet Composer main window" width="860">
</p>

## Features

- **Two sources per sheet**: PDF (multi-page), images (PNG, JPG, BMP, TIFF, WebP) or text (file, clipboard or inline editor with font, size, alignment and bullets).
- **Sheet sizes**: A5, A4, A3 or a custom width x height from 50 to 1000 mm, in landscape or portrait.
- **Automatic layout**: tries side-by-side and stacked arrangements with 0/90 degree rotations and keeps the one that makes both items as large as possible. Manual rotation (0/90/180/270) per source is also available.
- **Live preview** with margin and gap guides, plus the **real printed size in mm** and the scale of each source.
- **Multi-page jobs**: page *n* of source 1 is paired with page *n* of source 2. Single-page images and texts repeat on every sheet.
- **PDF export**: PDF and text stay vector, images are resampled to the chosen DPI (150 / 300 / 600) and never upscaled.
- **Printing**: standard Windows print dialog with page range, copies and any installed printer (including "Microsoft Print to PDF").
- **Remembers your settings**: sheet size, margins, rotations, quality, text style, last folders and window geometry.
- **Standalone EXE**: one file, no Python and no extra DLLs required on the target PC.

## Requirements

- Windows 10 or 11 (64-bit)
- Python 3.10 or newer (only to run from source or to build the EXE)

## Run from source

```bat
git clone https://github.com/amigatronic/sheet-composer.git
cd sheet-composer
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python sheet_composer.py
```

Try it with the files in [`examples/`](examples/): load `sample_label.pdf` as source 1 and `sample_note.txt` as source 2.

## Usage

1. Choose **Source 1** and **Source 2** with *File...*, *Paste* (image, file or text from the clipboard) or *Inline Text*. One source is enough.
2. Pick the **Sheet size** and orientation. For *Custom size* enter width and height in mm; the orientation is then used exactly as entered.
3. Adjust **margin**, **gap** and, if needed, the rotation of each source. Leave *Autonomous rotation and layout* enabled for the best fit.
4. Check the preview. Red outlines show where each source lands and its size in mm.
5. Click **Save PDF** or **Print...**.

The output file name follows the sheet size automatically (`name_A4.pdf`, `name_250x400mm.pdf`). A name you type yourself without a size suffix is never changed.

### Printing notes

Pages are printed full-bleed at the chosen quality. Most printers cannot print the outer 3-5 mm of the paper, so keep the *Outer margin* above that value. For very large sheets the raster resolution is lowered automatically to keep a page under 80 megapixels.

## Settings

Settings are stored in `%APPDATA%\SheetComposer\SheetComposer.ini`. Delete the file to restore the defaults. The loaded sources are not saved.

## Build the EXE

Requires Python 3.10+ and the **Microsoft C++ Build Tools** (workload *Desktop development with C++*).

```bat
scripts\build_exe.bat
```

The script checks the environment, installs missing build packages, verifies that every DLL needed by PySide6 and PyMuPDF can be resolved, then compiles with [Nuitka](https://nuitka.net/) in `--onefile` mode. The result is `dist\sheet_composer.exe`.

- `scripts\build_exe.bat debug` builds `dist\sheet_composer_debug.exe` with a visible console, useful to read start-up errors.
- The version comes from `__version__` in `sheet_composer.py`.
- On first start the EXE extracts itself to `%LOCALAPPDATA%\SheetComposer\<version>` (a few seconds). Later starts are fast.
- `pymupdf\mupdf.py` is too large to be compiled to C by MSVC, so it is shipped as plain source and loaded by a small import hook in `sheet_composer.py`. Details are in the comments of the script and of `build_exe.bat`.

## Tests

```bat
pip install -r requirements-dev.txt
python -m pytest
```

The tests run headless (`QT_QPA_PLATFORM=offscreen`) and cover the layout engine, export page sizes, rotation consistency, file naming, settings and printing to PDF.

## Project structure

```
sheet_composer.py        Application (engine + Qt GUI)
assets/                  Icon (.ico) and logo
scripts/build_exe.bat    EXE build (Nuitka)
scripts/check_dlls.py    Pre-build DLL dependency check
examples/                Sample label and note
tests/                   pytest suite
.github/workflows/       CI (tests) and release (EXE) pipelines
```

## Known limitations

- Two sources per sheet (no grid of many items yet).
- Windows only; other platforms are neither tested nor supported.
- Text is laid out character by character (no kerning), which is fine for labels but not for typesetting.

## License

Sheet Composer is released under the **GNU Affero General Public License v3.0** (see [LICENSE](LICENSE)). The AGPL is required because the app uses [PyMuPDF](https://pymupdf.readthedocs.io/), which is available under the AGPL-3.0 or a commercial license. Third-party components are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
"# sheet-composer" 
