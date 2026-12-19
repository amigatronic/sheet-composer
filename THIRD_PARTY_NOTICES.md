# Third-party notices

Sheet Composer uses the following components. This file is informational and is not legal advice; always refer to the original license texts.

| Component | Use | License |
|---|---|---|
| [PyMuPDF](https://github.com/pymupdf/PyMuPDF) / MuPDF | PDF reading, composing and rendering | GNU AGPL-3.0, or a commercial license from Artifex |
| [PySide6](https://doc.qt.io/qtforpython-6/) (Qt for Python) | User interface, printing | LGPL-3.0 (also available under GPL-2.0/3.0 and a commercial license) |
| Qt 6 | Libraries bundled with PySide6 | LGPL-3.0 (also available under GPL-2.0/3.0 and a commercial license) |
| [Nuitka](https://nuitka.net/) | Build tool for the standalone EXE (not part of the app at run time) | Apache-2.0 |
| [Python](https://www.python.org/) | Runtime embedded in the EXE | PSF License |

## Notes

- **PyMuPDF is AGPL-3.0.** That is why this project is licensed under the AGPL-3.0. If you want to distribute a derivative work under different terms, you need a commercial license from Artifex or a different PDF library.
- **Qt/PySide6 is LGPL-3.0.** In the standalone EXE the Qt libraries are shipped as separate DLL files extracted at start-up; the corresponding Qt source code is available from <https://www.qt.io/offline-installers> and <https://download.qt.io/>.
- The icon in `assets/` was created for this project and is covered by the project license.
