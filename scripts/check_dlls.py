"""Pre-build DLL check for Sheet Composer (Windows, 64-bit Python).

Walks the binary dependencies of the Python packages the app needs
(PySide6/shiboken6 and PyMuPDF) and verifies that every imported DLL can
be resolved, either from the packages, the Python installation or the
Windows system folder. Exit code 0 = OK, 1 = problems found.

Requires: pip install pefile
"""

import importlib.util
import os
import struct
import sys
from pathlib import Path

import pefile

MACHINE_AMD64 = 0x8664
MACHINE_I386 = 0x014C

# Files that must exist: (package, glob relative to package dir, required)
REQUIRED_FILES = [
    ("PySide6", "QtCore*.pyd", True),
    ("PySide6", "QtGui*.pyd", True),
    ("PySide6", "QtWidgets*.pyd", True),
    ("PySide6", "QtPrintSupport*.pyd", True),
    ("PySide6", "pyside6*.dll", True),
    ("PySide6", "Qt6Core.dll", True),
    ("PySide6", "Qt6Gui.dll", True),
    ("PySide6", "Qt6Widgets.dll", True),
    ("PySide6", "Qt6PrintSupport.dll", True),
    ("PySide6", "plugins/platforms/qwindows.dll", True),
    ("PySide6", "plugins/printsupport/*.dll", False),  # Qt6: print support is built in
    ("PySide6", "plugins/styles/*.dll", False),
    ("PySide6", "plugins/imageformats/*.dll", False),
    ("shiboken6", "shiboken6*.dll", True),
    ("shiboken6", "Shiboken*.pyd", False),
    ("pymupdf", "_mupdf*.pyd", True),
    ("pymupdf", "mupdfcpp*.dll", True),
    ("pymupdf", "_extra*.pyd", False),
]

# Windows "API sets" are virtual DLLs resolved by the loader itself
VIRTUAL_PREFIXES = ("api-ms-win-", "ext-ms-")
VC_RUNTIME = ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "msvcp140_1.dll")


def package_dir(name: str) -> Path | None:
    """Locate an installed package folder without importing it."""
    spec = importlib.util.find_spec(name)
    if spec is None or not spec.submodule_search_locations:
        return None
    return Path(list(spec.submodule_search_locations)[0])


def index_dir(path: Path) -> dict[str, Path]:
    """Map lower-case DLL/PYD names to paths for one folder (non-recursive)."""
    found: dict[str, Path] = {}
    if path.is_dir():
        for entry in path.iterdir():
            if entry.suffix.lower() in (".dll", ".pyd", ".drv", ".ocx", ".cpl"):
                found[entry.name.lower()] = entry
    return found


def read_imports(path: Path) -> tuple[list[str], int]:
    """Return (imported DLL names, machine type) for a PE file."""
    pe = pefile.PE(str(path), fast_load=True)
    try:
        pe.parse_data_directories(
            directories=[
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"],
            ]
        )
        names: list[str] = []
        for attr in ("DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT"):
            for entry in getattr(pe, attr, []) or []:
                names.append(entry.dll.decode("ascii", "replace"))
        return names, pe.FILE_HEADER.Machine
    finally:
        pe.close()


def resolve_all(
    roots: list[Path],
    app_dirs: list[Path],
    system_dirs: list[Path],
    expected_machine: int = MACHINE_AMD64,
) -> dict:
    """Follow the import graph from roots; classify every imported DLL.

    app_dirs: folders whose DLLs Nuitka will bundle (packages, Python install).
    system_dirs: Windows folders that always exist on the target PC.
    """
    app_index: dict[str, Path] = {}
    for folder in app_dirs:
        app_index.update(index_dir(folder))
    sys_index: dict[str, Path] = {}
    for folder in system_dirs:
        sys_index.update(index_dir(folder))

    bundled: dict[str, Path] = {}  # dll name -> path found in app dirs
    system: set[str] = set()
    missing: dict[str, set[str]] = {}  # dll name -> importers
    bad_machine: list[Path] = []
    unreadable: list[tuple[Path, str]] = []

    seen: set[Path] = set()
    queue = list(roots)
    while queue:
        current = queue.pop()
        if current in seen:
            continue
        seen.add(current)
        try:
            imports, machine = read_imports(current)
        except Exception as exc:  # corrupt or non-PE file
            unreadable.append((current, str(exc)))
            continue
        if machine != expected_machine:
            bad_machine.append(current)

        local = index_dir(current.parent)
        for name in imports:
            low = name.lower()
            if low.startswith(VIRTUAL_PREFIXES):
                continue
            if low in local:
                target = local[low]
            elif low in app_index:
                target = app_index[low]
            elif low in sys_index:
                system.add(low)
                continue
            else:
                missing.setdefault(low, set()).add(current.name)
                continue
            bundled[low] = target
            queue.append(target)

    return {
        "scanned": seen,
        "bundled": bundled,
        "system": system,
        "missing": missing,
        "bad_machine": bad_machine,
        "unreadable": unreadable,
    }


def main() -> int:
    ok = True
    print("=== DLL pre-build check ===")
    print(f"Python : {sys.version.split()[0]} ({struct.calcsize('P') * 8}-bit) at {sys.base_prefix}")
    if struct.calcsize("P") != 8:
        print("[ERROR] A 64-bit Python is required.")
        return 1

    # 1) Locate packages
    packages: dict[str, Path] = {}
    for name in ("PySide6", "shiboken6", "pymupdf"):
        pdir = package_dir(name)
        if pdir is None:
            print(f"[ERROR] Package not installed: {name}")
            ok = False
        else:
            packages[name] = pdir
            print(f"[OK]    {name}: {pdir}")
    if not ok:
        return 1

    # 2) Required files must exist
    roots: list[Path] = []
    optional_roots: list[Path] = []
    for pkg, pattern, required in REQUIRED_FILES:
        matches = sorted(packages[pkg].glob(pattern))
        if not matches:
            if required:
                print(f"[ERROR] Missing file: {pkg}/{pattern}")
                ok = False
            else:
                print(f"[WARN]  Optional file not found: {pkg}/{pattern}")
            continue
        binaries = [m for m in matches if m.suffix.lower() in (".dll", ".pyd")]
        (roots if required else optional_roots).extend(binaries)

    # 3) Dependency walk
    base = Path(sys.base_prefix)
    app_dirs = [*packages.values(), packages["PySide6"] / "plugins", base, base / "DLLs"]
    app_dirs += [p.parent for p in (*roots, *optional_roots)]
    sysroot = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    system_dirs = [sysroot / "System32"]

    result = resolve_all(roots, app_dirs, system_dirs)
    print(f"[INFO]  Binaries scanned: {len(result['scanned'])}")
    print(f"[INFO]  DLLs that will be bundled into the EXE: {len(result['bundled'])}")

    for name in VC_RUNTIME:
        if name in result["bundled"]:
            print(f"[OK]    {name} bundled from {result['bundled'][name].parent}")
        elif name in result["system"]:
            print(f"[INFO]  {name} found only in System32 (VC++ Redistributable installed here)")

    for path, err in result["unreadable"]:
        print(f"[ERROR] Cannot parse {path}: {err}")
        ok = False
    for path in result["bad_machine"]:
        print(f"[ERROR] Not a 64-bit binary: {path}")
        ok = False
    for dll, importers in sorted(result["missing"].items()):
        who = ", ".join(sorted(importers)[:4])
        print(f"[ERROR] Unresolved dependency: {dll} (needed by {who})")
        ok = False

    # Optional binaries (e.g. unused Qt plugins): problems are warnings only
    if optional_roots:
        opt = resolve_all(optional_roots, app_dirs, system_dirs)
        for dll, importers in sorted(opt["missing"].items()):
            if dll in result["missing"]:
                continue
            who = ", ".join(sorted(importers)[:4])
            print(f"[WARN]  Optional plugin has unresolved dependency: {dll} (needed by {who}); "
                  "it will be excluded from the EXE")

    if any(n in result["missing"] for n in VC_RUNTIME):
        print("        -> Install the Microsoft Visual C++ 2015-2022 Redistributable (x64) and retry.")

    print("=== RESULT:", "OK" if ok else "FAILED", "===")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
