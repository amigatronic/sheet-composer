"""Shared fixtures: headless Qt, isolated settings, sample sources."""

import functools
import os

# Must be set before PySide6 is imported anywhere
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

import sheet_composer as sc


@pytest.fixture(scope="session")
def qapp():
    """One QApplication for the whole test session."""
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path):
    """Redirect QSettings to a temp folder so tests never touch real settings."""
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "cfg"))


@pytest.fixture
def sample_pdf(tmp_path):
    """300 x 200 pt PDF with a red square in the top-left corner."""
    path = tmp_path / "sample.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.draw_rect(pymupdf.Rect(0, 0, 60, 60), color=None, fill=(1, 0, 0))
    doc.save(path)
    doc.close()
    return str(path)


@pytest.fixture
def sample_png(tmp_path):
    """400 x 240 px PNG with a red square in the top-left corner."""
    path = tmp_path / "sample.png"
    img = QImage(400, 240, QImage.Format.Format_RGB32)
    img.fill(QColor("white"))
    for x in range(60):
        for y in range(60):
            img.setPixelColor(x, y, QColor(255, 0, 0))
    img.save(str(path))
    return str(path)


@pytest.fixture
def sample_txt(tmp_path):
    """Small text file."""
    path = tmp_path / "sample.txt"
    path.write_text("Label text\nSecond line\n", encoding="utf-8")
    return str(path)


@pytest.fixture(scope="session", autouse=True)
def cached_font_discovery():
    """Scanning the system fonts is slow: do it once per test session."""
    original = sc._discover_system_fonts
    sc._discover_system_fonts = functools.lru_cache(maxsize=1)(original)
    yield
    sc._discover_system_fonts = original
