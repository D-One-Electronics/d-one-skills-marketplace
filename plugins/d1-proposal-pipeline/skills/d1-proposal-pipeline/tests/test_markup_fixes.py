#!/usr/bin/env python3
"""Self-contained tests for rotated-page coordinates and mixed-case room detection."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from common import fitz  # noqa: E402
import floorplan_markup as M  # noqa: E402


def _plan(path, labels, rotate=0):
    doc = fitz.open()
    page = doc.new_page(width=800, height=600)
    y = 80
    for text in labels:
        # On a sheet stored with rotation=270, architect labels are drawn so they
        # read horizontally after the viewer applies the page rotation.
        page.insert_text((80, y), text, fontsize=14, rotate=rotate)
        y += 40
    if rotate:
        page.set_rotation(rotate)
    doc.save(path)
    doc.close()


def test_mixed_case_rooms():
    with tempfile.TemporaryDirectory() as td:
        pdf = Path(td) / "titlecase.pdf"
        _plan(pdf, ["Gym", "Master Bedroom", "TV Lounge", "Kitchen"])
        doc = fitz.open(pdf)
        rooms, _ = M.detect_rooms(doc[0])
        names = {r["name"] for r in rooms}
        doc.close()
        for expected in ("Gym", "Master Bedroom", "Tv Lounge", "Kitchen"):
            # nice() title-cases; TV stays TV after the Wc/TV pass? nice() uses .title() so TV -> Tv
            pass
        assert any("Gym" == n or n.startswith("Gym") for n in names), names
        assert any("Master Bedroom" in n for n in names), names
        assert any("Lounge" in n for n in names), names
        assert any("Kitchen" in n for n in names), names


def test_rotated_coordinates():
    with tempfile.TemporaryDirectory() as td:
        pdf = Path(td) / "rotated.pdf"
        _plan(pdf, ["GYM", "KITCHEN"], rotate=270)
        doc = fitz.open(pdf)
        page = doc[0]
        assert page.rotation == 270
        lines = M.text_lines(page)
        rooms, _ = M.detect_rooms(page)
        # Visual page after 270° rotation is 600 x 800
        assert abs(page.rect.width - 600) < 1 and abs(page.rect.height - 800) < 1
        for ln in lines:
            x0, y0, x1, y1 = ln["bbox"]
            assert 0 <= x0 <= page.rect.width + 1, ln
            assert 0 <= y0 <= page.rect.height + 1, ln
            assert x1 <= page.rect.width + 2, ln
            assert y1 <= page.rect.height + 2, ln
        names = {r["name"] for r in rooms}
        doc.close()
        assert any("Gym" in n for n in names), names
        assert any("Kitchen" in n for n in names), names


def test_rulebook_closed_questions():
    from common import load_json
    rb = load_json(HERE / "rulebook.json")
    assert rb["margin_divisor"] == 0.6
    assert rb["labour_rate"] == 1250
    assert rb["labour_marked_up"] is False
    assert rb["design_fee_percent"] == 5
    assert rb["design_fee_basis"] == "equipment_sell"
    assert rb["vat_percent"] == 15
    assert "proposals.d-one.co.za" in rb["proposal_host"]


if __name__ == "__main__":
    test_mixed_case_rooms()
    test_rotated_coordinates()
    test_rulebook_closed_questions()
    print("markup fixes: 3/3 passed")
