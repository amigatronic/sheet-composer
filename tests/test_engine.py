"""Layout engine, export and file-name helpers (no GUI)."""

import os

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


# --------------------------------------------------------------------------
# Engine-level validation (inputs that bypass the UI limits)
# --------------------------------------------------------------------------


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), 0.0, -100.0, 5.0, 5000.0])
def test_custom_sheet_rejects_invalid_sizes(bad):
    with pytest.raises(ValueError):
        sc.make_page_spec(sc.CUSTOM_PAPER, True, bad, 200.0)
    with pytest.raises(ValueError):
        sc.make_page_spec(sc.CUSTOM_PAPER, True, 200.0, bad)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), 0.0, -1.0])
def test_page_spec_rejects_non_positive_or_non_finite(bad):
    with pytest.raises(ValueError):
        sc.PageSpec("Custom", bad, 100.0)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1.0])
def test_layout_rejects_invalid_margin_and_gap(sample_pdf, bad):
    sheet = sc.make_page_spec("A4", True)
    src = sc._open_source_from_file(sample_pdf)
    with pytest.raises(ValueError):
        sc.render_page(src, None, 0, bad, 3.0, sheet, True)
    with pytest.raises(ValueError):
        sc.render_page(src, None, 0, 4.0, bad, sheet, True)


# --------------------------------------------------------------------------
# Text wrapping: no text may be cut off at the page edge
# --------------------------------------------------------------------------


def _wrap(text, max_width=200.0, font_size=11.0):
    font = pymupdf.Font("helv")
    return sc._wrap_line_words(text, font_size, max_width, font, None), font


@pytest.mark.parametrize(
    "text",
    [
        "A" * 300,
        "https://example.com/" + "path/" * 60,
        "short " + "x" * 200 + " tail",
        "漢字" * 120,  # no spaces at all (CJK-like)
    ],
)
def test_wrapping_never_exceeds_width_and_keeps_every_character(text):
    lines, font = _wrap(text)
    for line in lines:
        assert sc._measure_text(line, 11.0, font, None) <= 200.0 + 1e-6
    # Only whitespace may be added or removed by wrapping
    assert "".join(lines).replace(" ", "") == text.replace(" ", "")


def test_normal_text_still_wraps_on_spaces():
    lines, _ = _wrap("alpha beta gamma delta " * 8)
    assert len(lines) > 1
    assert " ".join(lines).split() == ("alpha beta gamma delta " * 8).split()


def test_long_word_is_fully_visible_on_the_rendered_source(tmp_path):
    path = tmp_path / "long.txt"
    path.write_text("B" * 300, encoding="utf-8")
    page = sc._open_source_from_file(str(path)).doc[0]
    assert page.get_text().count("B") == 300


# --------------------------------------------------------------------------
# Export safety and robustness
# --------------------------------------------------------------------------


def test_output_cannot_be_a_hard_link_of_a_source(tmp_path, sample_pdf):
    link = tmp_path / "linked.pdf"
    try:
        os.link(sample_pdf, link)
    except OSError:
        pytest.skip("hard links are not available here")
    with pytest.raises(ValueError):
        sc.merge_sources(sc._open_source_from_file(sample_pdf), None, str(link))


def test_output_cannot_overwrite_a_source(sample_pdf):
    with pytest.raises(ValueError):
        sc.merge_sources(sc._open_source_from_file(sample_pdf), None, sample_pdf)


def test_mixed_page_sizes_and_rotations_export_to_the_sheet_size(tmp_path):
    doc = pymupdf.open()
    doc.new_page(width=300, height=200)
    doc.new_page(width=100, height=400)
    rotated = doc.new_page(width=200, height=200)
    rotated.set_rotation(90)
    src_path = str(tmp_path / "mixed.pdf")
    doc.save(src_path)
    doc.close()

    out = str(tmp_path / "out.pdf")
    sheet = sc.make_page_spec("A4", True)
    assert sc.merge_sources(sc._open_source_from_file(src_path), None, out, sheet=sheet) == 3
    with pymupdf.open(out) as result:
        assert [tuple(round(v) for v in _size_mm(p.rect)) for p in result] == [(297, 210)] * 3


def test_repeated_single_page_sources_pair_with_every_page_of_a_pdf(tmp_path, sample_png):
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page(width=300, height=200)
    multi = str(tmp_path / "multi.pdf")
    doc.save(multi)
    doc.close()

    out = str(tmp_path / "out.pdf")
    pages = sc.merge_sources(sc._open_source_from_file(multi), sc._open_source_from_file(sample_png), out)
    assert pages == 3


@pytest.mark.parametrize("content", ["", "   \n \n"])
def test_empty_or_whitespace_text_is_rejected(tmp_path, content):
    path = tmp_path / "empty.txt"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError):
        sc._open_source_from_file(str(path))


def test_failed_export_keeps_existing_output_and_leaves_no_temp_files(tmp_path, sample_pdf, monkeypatch):
    out = tmp_path / "out.pdf"
    out.write_bytes(b"previous content")

    def boom(*_args, **_kwargs):
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(sc, "_compose_page", boom)
    with pytest.raises(RuntimeError):
        sc.merge_sources(sc._open_source_from_file(sample_pdf), None, str(out))
    assert out.read_bytes() == b"previous content"
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".")] == []
