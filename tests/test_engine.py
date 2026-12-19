"""Layout engine, export and file-name helpers (no GUI)."""

import pymupdf
import pytest

import sheet_composer as sc


def _size_mm(rect) -> tuple[float, float]:
    return rect.width / sc.MM_TO_PT, rect.height / sc.MM_TO_PT


def _red_center(pix):
    """Normalized (x, y) center of the red pixels, or None."""
    xs, ys = [], []
    for y in range(0, pix.height, 3):
        for x in range(0, pix.width, 3):
            r, g, b = pix.pixel(x, y)[:3]
            if r > 200 and g < 60 and b < 60:
                xs.append(x)
                ys.append(y)
    if not xs:
        return None
    return sum(xs) / len(xs) / pix.width, sum(ys) / len(ys) / pix.height


def test_page_spec_standard_sizes():
    assert sc.make_page_spec("A4", True) == sc.PageSpec("A4", 297.0, 210.0)
    assert sc.make_page_spec("A4", False) == sc.PageSpec("A4", 210.0, 297.0)
    assert sc.make_page_spec("A3", True).width_mm == 420.0
    assert sc.make_page_spec("A5", False).is_landscape is False


def test_page_spec_custom_is_used_as_entered():
    spec = sc.make_page_spec(sc.CUSTOM_PAPER, True, 250.0, 400.0)
    assert (spec.name, spec.width_mm, spec.height_mm) == ("Custom", 250.0, 400.0)


def test_sheet_tag():
    assert sc.sheet_tag(sc.make_page_spec("A4", True)) == "A4"
    assert sc.sheet_tag(sc.make_page_spec(sc.CUSTOM_PAPER, True, 250.0, 400.0)) == "250x400mm"
    assert sc.sheet_tag(sc.make_page_spec(sc.CUSTOM_PAPER, True, 99.5, 150.0)) == "99.5x150mm"


@pytest.mark.parametrize(
    "paper, landscape, custom, expected_mm",
    [
        ("A5", True, None, (210, 148)),
        ("A4", True, None, (297, 210)),
        ("A4", False, None, (210, 297)),
        ("A3", True, None, (420, 297)),
        ("A3", False, None, (297, 420)),
        (sc.CUSTOM_PAPER, True, (250.0, 400.0), (250, 400)),
    ],
)
def test_export_page_size(tmp_path, sample_pdf, sample_txt, paper, landscape, custom, expected_mm):
    sheet = sc.make_page_spec(paper, landscape, *(custom or (210.0, 148.0)))
    out = str(tmp_path / "out.pdf")
    pages = sc.merge_sources(
        sc._open_source_from_file(sample_pdf), sc._open_source_from_file(sample_txt), out, sheet=sheet
    )
    with pymupdf.open(out) as doc:
        assert pages == len(doc) == 1
        w, h = _size_mm(doc[0].rect)
    assert (round(w), round(h)) == expected_mm


def test_export_with_a_single_source(tmp_path, sample_pdf):
    out = str(tmp_path / "one.pdf")
    assert sc.merge_sources(sc._open_source_from_file(sample_pdf), None, out) == 1


def test_export_without_sources_raises(tmp_path):
    with pytest.raises(ValueError):
        sc.merge_sources(None, None, str(tmp_path / "none.pdf"))


def test_text_source_stays_vector(tmp_path, sample_txt):
    out = str(tmp_path / "text.pdf")
    sc.merge_sources(sc._open_source_from_file(sample_txt), None, out)
    with pymupdf.open(out) as doc:
        assert "Label text" in doc[0].get_text()


@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_manual_rotation_is_consistent_between_pdf_and_image(sample_pdf, sample_png, rot):
    """PDF/text (vector) and images (raster) must rotate in the same direction."""
    sheet = sc.make_page_spec("A5", True)
    centers = []
    for path in (sample_pdf, sample_png):
        doc, _plan = sc.render_page(
            sc._open_source_from_file(path), None, 0, 4.0, 3.0, sheet, False, manual_rot_a=rot, dpi=130
        )
        centers.append(_red_center(doc[0].get_pixmap(dpi=60)))
        doc.close()
    for a, b in zip(*centers):
        assert abs(a - b) < 0.05


def test_invalid_layout_is_rejected(sample_pdf):
    with pytest.raises(ValueError):
        sc.render_page(
            sc._open_source_from_file(sample_pdf), None, 0, 100.0, 3.0, sc.make_page_spec("A5", True), True
        )


@pytest.mark.parametrize(
    "name, expected",
    [
        ("labels_A5.pdf", True),
        ("labels_A4.pdf", True),
        ("labels_250x400mm.pdf", True),
        ("labels_99.5x150mm.pdf", True),
        ("labels_Custom.pdf", True),
        ("my_labels.pdf", False),
    ],
)
def test_sheet_suffix_regex(name, expected):
    assert bool(sc.SHEET_SUFFIX_RE.search(name[:-4])) is expected
