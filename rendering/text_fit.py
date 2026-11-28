"""Shrink-to-fit for text boxes (`style.overflow == "shrink"`).

WeasyPrint has no auto-fit, so we measure the text with the same font file
(found through fontconfig) and choose the largest size that fits the box.
Measurement is approximate (no kerning/shaping differences), so a small
safety margin is applied.
"""

import logging
import shutil
import subprocess
from functools import lru_cache

from PIL import ImageFont

logger = logging.getLogger(__name__)

MM_TO_PT = 72 / 25.4
REF_SIZE = 100  # measure at 100pt, scale linearly
SAFETY = 0.96
STEP_PT = 0.5


@lru_cache(maxsize=64)
def _font_path(family: str, bold: bool, italic: bool) -> str | None:
    if not shutil.which("fc-match"):
        return None
    pattern = family + (":bold" if bold else "") + (":italic" if italic else "")
    try:
        out = subprocess.run(
            ["fc-match", "-f", "%{file}", pattern], capture_output=True, text=True, timeout=5, check=True
        ).stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return None
    return out or None


@lru_cache(maxsize=64)
def _ref_font(family: str, bold: bool, italic: bool):
    path = _font_path(family, bold, italic)
    if not path:
        return None
    try:
        return ImageFont.truetype(path, REF_SIZE)
    except OSError:
        logger.warning("Could not load font file %s", path)
        return None


def _line_count(font, text: str, size: float, width_pt: float, letter_spacing: float) -> int:
    scale = size / REF_SIZE

    def length(s: str) -> float:
        return font.getlength(s) * scale + letter_spacing * len(s)

    lines = 0
    for paragraph in text.split("\n"):
        words = paragraph.split(" ")
        current = ""
        lines += 1
        for word in words:
            candidate = f"{current} {word}" if current else word
            if length(candidate) <= width_pt:
                current = candidate
                continue
            if current:
                lines += 1
            # a single word longer than the line wraps by characters
            while length(word) > width_pt and len(word) > 1:
                cut = len(word)
                while cut > 1 and length(word[:cut]) > width_pt:
                    cut -= 1
                word = word[cut:]
                lines += 1
            current = word
    return lines


def fit_font_size(text: str, style: dict, box_w_mm: float, box_h_mm: float) -> float:
    """Largest font size (pt) between min_font_size and font_size that fits."""
    max_size = float(style["font_size"])
    min_size = min(float(style.get("min_font_size", 6)), max_size)
    if not text:
        return max_size
    font = _ref_font(style["font_family"], style.get("bold", False), style.get("italic", False))
    if font is None:
        return max_size

    pad = float(style.get("padding_mm", 0)) + float(style.get("border_width_mm", 0))
    width_pt = (box_w_mm - 2 * pad) * MM_TO_PT * SAFETY
    height_pt = (box_h_mm - 2 * pad) * MM_TO_PT
    if width_pt <= 0 or height_pt <= 0:
        return min_size

    if style.get("uppercase"):
        text = text.upper()
    line_height = float(style.get("line_height", 1.2))
    spacing = float(style.get("letter_spacing", 0))

    size = max_size
    while size >= min_size:
        if _line_count(font, text, size, width_pt, spacing) * size * line_height <= height_pt:
            return size
        size -= STEP_PT
    return min_size
