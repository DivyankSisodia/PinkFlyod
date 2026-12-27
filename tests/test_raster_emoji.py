"""Colour emoji in overlay text: Anton/Inter have no pictographs, so emoji runs are drawn with
the bundled colour emoji font while the surrounding text keeps the caption font."""
import pytest

from shorts_studio.render import raster
from shorts_studio.render.raster import _segments, _text_w, draw, font

FRAME = [540, 960]
SAFE = {"x": 20, "y": 20, "w": 500, "h": 920}
STYLE = {"font_family": "Anton", "font_size_px": 64, "color": "#FFFFFF", "stroke_color": "#000000",
         "stroke_px": 5, "box_color": None, "uppercase": True}

needs_emoji = pytest.mark.skipif(raster._emoji_font_file() is None, reason="no colour emoji font available")


def _coloured_pixels(img) -> int:
    """Pixels that are neither ink, stroke nor transparent: only a colour glyph produces these."""
    data = img.get_flattened_data() if hasattr(img, "get_flattened_data") else img.getdata()
    return sum(1 for r, g, b, a in data
               if a > 128 and max(r, g, b) - min(r, g, b) > 60)


def test_emoji_segments_measured_as_one_glyph():
    f = font("Anton", 90)
    assert abs(_text_w(f, "❤️") - _text_w(f, "❤")) < 1.0          # VS16 adds no tile
    assert abs(_text_w(f, "👍🏽") - _text_w(f, "👍")) < 1.0        # skin tone is not a separate tile
    assert _text_w(f, "🔥") > _text_w(f, "A")                     # emoji advance, not .notdef width
    assert _segments("GO 🔥 GO", f)[0] == [(False, "GO "), (True, "🔥"), (False, " GO")]


@needs_emoji
def test_text_overlay_draws_colour_emoji():
    spec = {"kind": "text", "frame": FRAME, "safe": SAFE, "text": "WAIT FOR IT 🔥",
            "anchor": {"x": 0.5, "y": 0.18}, "style": STYLE}
    img, meta = draw(spec)
    assert img.size == (540, 960)
    assert _coloured_pixels(img) > 200
    x, y, w, h = meta["bbox"]
    assert SAFE["x"] - 0.5 <= x and SAFE["y"] - 0.5 <= y
    assert x + w <= SAFE["x"] + SAFE["w"] + 0.5 and y + h <= SAFE["y"] + SAFE["h"] + 0.5


@needs_emoji
def test_caption_word_emoji_draws_colour():
    spec = {"kind": "caption", "frame": FRAME, "safe": SAFE, "words": ["INSANE", "🔥"],
            "style": STYLE, "preset": "bold", "anchor_y": 0.5, "active": None,
            "active_color": None, "emphasis": [False, False], "emphasis_color": None}
    img, _ = draw(spec)
    assert _coloured_pixels(img) > 200


@needs_emoji
def test_title_bar_shrinks_to_fit_emoji_width():
    spec = {"kind": "title_bar", "frame": FRAME, "safe": SAFE, "text": "TOP FAILS 🔥🔥🔥", "height": 80,
            "position": "top", "background": "#000000", "style": STYLE}
    img, meta = draw(spec)
    assert _coloured_pixels(img) > 200
    x, _, w, _ = meta["bbox"]
    assert x >= SAFE["x"] - 0.5 and x + w <= SAFE["x"] + SAFE["w"] + 0.5


def test_missing_emoji_font_falls_back_without_crashing(monkeypatch):
    monkeypatch.setattr(raster, "_emoji_font", lambda target_px: (None, 0))
    spec = {"kind": "text", "frame": FRAME, "safe": SAFE, "text": "WAIT 🔥",
            "anchor": {"x": 0.5, "y": 0.18}, "style": STYLE}
    img, _ = draw(spec)  # the old .notdef behaviour, but no exception
    assert img.size == (540, 960)
