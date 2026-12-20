# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [1.0.1] - 2026-12-20

### Fixed
- Text sources lost characters when a word was wider than the text column (long URLs, identifiers, text without spaces such as CJK): the overflow was cut off at the page edge. Oversized words are now split by characters.
- A custom sheet size of NaN was silently accepted by the engine and produced a default Letter-size page. Sheet sizes (and margin/gap values) are now validated at the engine level with clear error messages.
- An invalid value in the settings file no longer discards the other settings: each key falls back to its default on its own.

### Added
- Log file `%LOCALAPPDATA%\SheetComposer\sheet_composer.log` with invalid settings, settings read/write errors and unhandled exceptions (the EXE has no console).
- More tests: engine validation, text wrapping, hard-linked output, mixed page sizes/rotations, empty text, failed export and settings diagnostics.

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
