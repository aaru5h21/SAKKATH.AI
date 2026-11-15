"""OCR box maths and result lookup (no provider calls)."""

from __future__ import annotations

import pytest

from sakkath.errors import NotConfiguredError
from sakkath.tools.builtin.screen_vision import _scale_hits
from sakkath.vision.ocr import OcrLine, OcrResult, OcrWord, recognize


def test_word_and_line_centres_round_to_pixels():
    word = OcrWord(text="Open", x=10.2, y=20.4, width=30.0, height=10.0)
    assert word.center == (25, 25)
    assert word.to_dict()["center"] == [25, 25]

    line = OcrLine(text="Open File", x=10.0, y=20.0, width=100.0, height=20.0)
    assert line.center == (60, 30)


def test_find_prefers_lines_then_falls_back_to_words():
    result = OcrResult(
        text="Open File\nCancel",
        lines=[
            OcrLine(text="Open File", x=0, y=0, width=100, height=20),
            OcrLine(text="Cancel", x=0, y=30, width=60, height=20),
        ],
        words=[
            OcrWord(text="Open", x=0, y=0, width=40, height=20),
            OcrWord(text="File", x=50, y=0, width=40, height=20),
            OcrWord(text="Cancel", x=0, y=30, width=60, height=20),
        ],
        engine="test", width=200, height=100,
    )

    assert [hit["kind"] for hit in result.find("open file")] == ["line"]
    assert [hit["text"] for hit in result.find("cancel")] == ["Cancel"]
    assert result.find("Open File", case_sensitive=True)[0]["kind"] == "line"
    assert result.find("open", case_sensitive=True) == []

    word_only = OcrResult(
        text="", lines=[], words=[OcrWord(text="Settings", x=1, y=2, width=3, height=4)],
        engine="test", width=10, height=10,
    )
    assert word_only.find("set")[0]["kind"] == "word"
    assert word_only.find("") == []


def test_scale_hits_maps_image_space_to_screen_space():
    hits = [{
        "text": "OK", "kind": "word",
        "x": 5.0, "y": 10.0, "width": 20.0, "height": 10.0,
    }]

    unscaled = _scale_hits(hits, ox=0, oy=0, sx=1.0, sy=1.0, crop_x=0, crop_y=0)
    assert unscaled[0]["center"] == [15, 15]

    scaled = _scale_hits(
        hits, ox=-100, oy=-50, sx=2.0, sy=3.0, crop_x=10, crop_y=5)
    assert scaled[0]["screen_x"] == -70
    assert scaled[0]["screen_y"] == -5
    assert scaled[0]["screen_width"] == 40
    assert scaled[0]["screen_height"] == 30
    assert scaled[0]["center"] == [-50, 10]


async def test_recognize_rejects_disabled_and_unknown_engines():
    with pytest.raises(NotConfiguredError):
        await recognize(object(), engine="none")
    with pytest.raises(ValueError):
        await recognize(object(), engine="made-up")
