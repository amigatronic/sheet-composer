# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-19

First public release.

### Added
- Compose two sources (PDF, image, text) on A5, A4, A3 or custom-size sheets, in landscape or portrait.
- Automatic best-fit layout (side-by-side or stacked, with rotation) and manual rotation per source.
- Live preview with margin/gap guides and the printed size in mm and scale of each source.
- Multi-page jobs, PDF export with vector PDF/text and DPI-controlled images.
- Printing through the Windows print dialog, with page range and copies.
- Text sources from file, clipboard or an inline editor (font, size, alignment, bullets).
- Output file name suffix that follows the sheet size (`_A4`, `_250x400mm`).
- Persistent settings stored in `%APPDATA%\SheetComposer\SheetComposer.ini`.
- Standalone EXE build with a pre-build DLL check (`scripts\build_exe.bat`).
- Automated tests and GitHub Actions workflows (tests and release build).
