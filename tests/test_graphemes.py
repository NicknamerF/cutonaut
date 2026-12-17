from pathlib import Path

import pytest
from uniseg import unidata_version
from uniseg.graphemecluster import grapheme_cluster_boundaries

from cutonaut.common import CutonautError
from cutonaut.timeline import check_composition_text


def test_unicode_16_grapheme_break_conformance():
    assert unidata_version == "16.0.0"
    fixture = Path(__file__).with_name("fixtures") / "unicode-16.0.0" / "GraphemeBreakTest.txt"
    rows = fixture.read_text(encoding="utf-8").splitlines()
    assert rows[0] == "# GraphemeBreakTest-16.0.0.txt"
    cases = 0
    for line_number, row in enumerate(rows, 1):
        tokens = row.partition("#")[0].split()
        if not tokens:
            continue
        text = "".join(chr(int(token, 16)) for token in tokens[1::2])
        expected = [offset for offset, marker in enumerate(tokens[::2]) if marker == "\u00f7"]
        assert list(grapheme_cluster_boundaries(text)) == expected, f"{fixture}:{line_number}"
        cases += 1
    assert cases == 1093


@pytest.mark.parametrize("cluster", [
    "e\u0301",
    "\u0438\u0306",
    "\U0001f469\U0001f3fd\u200d\U0001f4bb",
    "\U0001f1f7\U0001f1fa",
    "\u0915\u094d\u0937",
    "\u0995\u09cd\u09b7",
])
def test_span_and_highlight_offsets_are_code_points_at_cluster_boundaries(cluster):
    content = cluster + "!"
    for field, style, error in (
        ("spans", {"bold": True}, "TEXT_SPAN"),
        ("highlights", {"start_ms": 0, "end_ms": 100, "color": "#00FF00"}, "TEXT_HIGHLIGHT"),
    ):
        row = {"start_char": 0, "end_char": len(cluster), **style}
        check_composition_text({"content": content, field: [row]}, 100, "/text")
        row["start_char"] = 1
        with pytest.raises(CutonautError) as failure:
            check_composition_text({"content": content, field: [row]}, 100, "/text")
        assert failure.value.code == error


def test_unicode_18_extension_starts_a_cluster_in_unicode_16():
    assert list(grapheme_cluster_boundaries("a\u05c8")) == [0, 1, 2]
    check_composition_text({"content": "a\u05c8", "spans": [{"start_char": 1, "end_char": 2}]}, 100, "/text")
