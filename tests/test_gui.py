"""Main window behaviour: output name, settings, preview info and printing."""

import os

import pymupdf
import pytest
from PySide6.QtCore import QMarginsF
from PySide6.QtGui import QPageLayout
from PySide6.QtPrintSupport import QPrinter

import sheet_composer as sc


@pytest.fixture
def window(qapp):
    win = sc.SheetComposerGui()
    yield win
    win.close()


def _select_paper(win, paper):
    win.paper_combo.setCurrentIndex(win.paper_combo.findData(paper))


def test_output_name_follows_sheet_size(window, sample_pdf):
    window._set_slot_source(True, sc._open_source_from_file(sample_pdf))
    name = lambda: os.path.basename(window.out_edit.text())  # noqa: E731

    assert name() == "sample_A5.pdf"
    _select_paper(window, "A4")
    assert name() == "sample_A4.pdf"
    _select_paper(window, sc.CUSTOM_PAPER)
    window.custom_w_spin.setValue(250.0)
    window.custom_h_spin.setValue(400.0)
    assert name() == "sample_250x400mm.pdf"
    _select_paper(window, "A3")
    assert name() == "sample_A3.pdf"


def test_manual_output_name_without_suffix_is_kept(window, sample_pdf, tmp_path):
    window._set_slot_source(True, sc._open_source_from_file(sample_pdf))
    window.out_edit.setText(str(tmp_path / "my_labels.pdf"))
    _select_paper(window, "A4")
    assert os.path.basename(window.out_edit.text()) == "my_labels.pdf"


def test_custom_size_disables_orientation(window):
    _select_paper(window, sc.CUSTOM_PAPER)
    assert not window.landscape_chk.isEnabled()
    _select_paper(window, "A4")
    assert window.landscape_chk.isEnabled()


def test_settings_roundtrip(qapp):
    win = sc.SheetComposerGui()
    _select_paper(win, "A3")
    win.landscape_chk.setChecked(False)
    win.margin_spin.setValue(12.5)
    win.gap_spin.setValue(7.0)
    win.autorotate_chk.setChecked(False)
    win.dims_chk.setChecked(False)
    win.custom_w_spin.setValue(333.0)
    win.inline_l.size_spin.setValue(17.0)
    win.close()  # saves settings

    restored = sc.SheetComposerGui()
    try:
        assert restored.paper_combo.currentData() == "A3"
        assert restored.landscape_chk.isChecked() is False
        assert restored.margin_spin.value() == 12.5
        assert restored.gap_spin.value() == 7.0
        assert restored.autorotate_chk.isChecked() is False
        assert restored.dims_chk.isChecked() is False
        assert restored.custom_w_spin.value() == 333.0
        assert restored.inline_l.size_spin.value() == 17.0
    finally:
        restored.close()


def test_corrupt_settings_do_not_break_startup(qapp):
    win = sc.SheetComposerGui()
    win.close()
    with open(sc.open_settings().fileName(), "w", encoding="utf-8") as fh:
        fh.write("[sheet]\npaper=zzz\ncustom_w=abc\n\x00garbage")
    again = sc.SheetComposerGui()
    try:
        assert again.paper_combo.currentData() in ("A5", "A4", "A3", sc.CUSTOM_PAPER)
    finally:
        again.close()


def test_invalid_setting_is_reported_and_valid_ones_are_still_applied(qapp, caplog):
    win = sc.SheetComposerGui()
    win.close()
    with open(sc.open_settings().fileName(), "w", encoding="utf-8") as fh:
        fh.write("[sheet]\npaper=A3\ncustom_w=abc\n[layout]\nmargin=9\ngap=nan\n")
    with caplog.at_level("WARNING", logger="sheet_composer"):
        restored = sc.SheetComposerGui()
    try:
        assert restored.paper_combo.currentData() == "A3"
        assert restored.margin_spin.value() == 9.0
        assert restored.custom_w_spin.value() == 210.0  # invalid value -> default
        assert restored.gap_spin.value() == 3.0  # NaN -> default
    finally:
        restored.close()
    messages = " ".join(record.getMessage() for record in caplog.records)
    assert "sheet/custom_w" in messages and "layout/gap" in messages


def test_preview_reports_source_sizes_in_mm(window, sample_pdf, sample_txt):
    window._set_slot_source(True, sc._open_source_from_file(sample_pdf))
    window._set_slot_source(False, sc._open_source_from_file(sample_txt))
    window._update_preview()
    info = window.plan_info.text()
    assert "S1 " in info and "S2 " in info and " mm" in info


@pytest.mark.parametrize("paper, expected_mm", [("A5", (210, 148)), ("A4", (297, 210)), ("A3", (420, 297))])
def test_print_to_pdf_uses_selected_sheet(window, sample_pdf, tmp_path, paper, expected_mm):
    window._set_slot_source(True, sc._open_source_from_file(sample_pdf))
    _select_paper(window, paper)
    sheet = window._current_sheet()

    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setOutputFileName(str(tmp_path / "printed.pdf"))
    printer.setPageSize(window._qt_page_size(sheet))
    printer.setPageOrientation(QPageLayout.Orientation.Landscape)
    printer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
    printer.setFullPage(True)
    window._print_pages(printer, 0, 0, 1)

    with pymupdf.open(str(tmp_path / "printed.pdf")) as doc:
        w, h = doc[0].rect.width / sc.MM_TO_PT, doc[0].rect.height / sc.MM_TO_PT
    assert (round(w), round(h)) == expected_mm
