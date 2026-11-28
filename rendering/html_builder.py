"""Build print HTML from a *validated* layout and *validated* data.

Safety model:
- Every data value goes through html.escape().
- Every style value was whitelisted by rendering.layout.validate_layout()
  (numbers, enums, #hex colours, known font names), so it can be put into
  CSS as is.
- Images are only ever `asset://<uuid>` (our uploads) or validated `data:`
  URIs; the URL fetcher refuses everything else.
"""

from html import escape

import segno

from .formatting import format_value
from .text_fit import fit_font_size

FALLBACK_FONTS = "'Noto Sans Devanagari', 'Noto Sans', 'DejaVu Sans', sans-serif"
VALIGN_FLEX = {"top": "flex-start", "middle": "center", "bottom": "flex-end"}


def _mm(v) -> str:
    return f"{float(v):.3f}mm"


def _font_stack(family: str) -> str:
    return f"'{family}', {FALLBACK_FONTS}"


def _box_css(el: dict) -> str:
    css = [
        f"left:{_mm(el['x'])}",
        f"top:{_mm(el['y'])}",
        f"width:{_mm(el['w'])}",
        f"height:{_mm(el['h'])}",
        f"z-index:{int(el.get('z', 0))}",
    ]
    if el.get("rotation"):
        css.append(f"transform:rotate({float(el['rotation'])}deg)")
    return ";".join(css) + ";"


def _border_css(style: dict) -> str:
    bw = float(style.get("border_width_mm") or 0)
    if bw > 0 and style.get("border_color"):
        return f"border:{_mm(bw)} solid {style['border_color']};"
    return ""


def _text_css(style: dict, font_size: float) -> str:
    css = [
        f"font-family:{_font_stack(style['font_family'])}",
        f"font-size:{font_size:.2f}pt",
        f"color:{style['color']}",
        f"text-align:{style['align']}",
        f"line-height:{style['line_height']}",
        f"font-weight:{700 if style.get('bold') else 400}",
        f"font-style:{'italic' if style.get('italic') else 'normal'}",
    ]
    if style.get("letter_spacing"):
        css.append(f"letter-spacing:{style['letter_spacing']}pt")
    if style.get("underline"):
        css.append("text-decoration:underline")
    if style.get("uppercase"):
        css.append("text-transform:uppercase")
    return ";".join(css) + ";"


# ── element renderers ───────────────────────────────────────────────────────

def _text(el, data):
    style = el["style"]
    if el["mode"] == "static":
        text = el.get("content", "")
    else:
        text = format_value(data.get(el["key"]), el.get("data_type", "string"), el.get("format"))

    font_size = style["font_size"]
    if style["overflow"] == "shrink":
        font_size = fit_font_size(text, style, el["w"], el["h"])

    outer = [
        _box_css(el),
        "display:flex;flex-direction:column;",
        f"justify-content:{VALIGN_FLEX[style['valign']]};",
        f"padding:{_mm(style['padding_mm'])};",
        _border_css(style),
    ]
    if style.get("background_color"):
        outer.append(f"background-color:{style['background_color']};")

    white_space = "pre" if style["overflow"] == "clip" else "pre-wrap"
    inner = _text_css(style, font_size) + f"white-space:{white_space};"
    return (
        f'<div class="el el-text" id="el-{el["id"]}" style="{"".join(outer)}">'
        f'<div class="txt" style="{inner}">{escape(text)}</div></div>'
    )


def _image(el, data):
    src = f"asset://{el['asset_id']}" if el["mode"] == "static" else data.get(el["key"])
    if not src:
        return ""
    style = f"object-fit:{el['fit']};"
    if el.get("opacity", 1) < 1:
        style += f"opacity:{el['opacity']};"
    return (
        f'<div class="el el-image" id="el-{el["id"]}" style="{_box_css(el)}">'
        f'<img src="{escape(src, quote=True)}" alt="" style="{style}"></div>'
    )


def _shape(el, _data):
    s = el["style"]
    css = [_box_css(el)]
    if el["shape"] == "line":
        thickness = _mm(max(float(s["border_width_mm"]), 0.1))
        if el["h"] == 0:
            css.append(f"height:{thickness};")
        if el["w"] == 0:
            css.append(f"width:{thickness};")
        css.append(f"background-color:{s['border_color']};")
    else:
        if s.get("fill_color"):
            css.append(f"background-color:{s['fill_color']};")
        css.append(_border_css(s))
        if el["shape"] == "ellipse":
            css.append("border-radius:50%;")
        elif s.get("radius_mm"):
            css.append(f"border-radius:{_mm(s['radius_mm'])};")
    return f'<div class="el el-shape" id="el-{el["id"]}" style="{"".join(css)}"></div>'


def _qrcode(el, data):
    content = el.get("content") if el["mode"] == "static" else data.get(el["key"])
    if not content:
        return ""
    s = el["style"]
    qr = segno.make(str(content), error=s["error_correction"])
    uri = qr.svg_data_uri(dark=s["color"], light=s["background_color"], border=1)
    return (
        f'<div class="el el-qr" id="el-{el["id"]}" style="{_box_css(el)}">'
        f'<img src="{escape(uri, quote=True)}" alt="" style="object-fit:contain;"></div>'
    )


def _table(el, data):
    s = el["style"]
    rows = data.get(el["key"]) or []
    sel = f"#el-{el['id']}"
    pad = _mm(s["cell_padding_mm"])
    bw = float(s["border_width_mm"])
    border = f"{_mm(bw)} solid {s['border_color']}" if bw > 0 else "none"
    css = [
        f"{sel} table{{width:100%;border-collapse:collapse;table-layout:fixed;"
        f"{_text_css(s, s['font_size'])}}}",
        f"{sel} th, {sel} td{{border:{border};padding:{pad};overflow:hidden;word-wrap:break-word;vertical-align:top;}}",
        f"{sel} th{{background-color:{s['header_background']};color:{s['header_color']};"
        f"font-weight:{700 if s['header_bold'] else 400};}}",
    ]
    if s.get("stripe_color"):
        css.append(f"{sel} tbody tr:nth-child(even) td{{background-color:{s['stripe_color']};}}")

    cols = el["columns"]
    colgroup = "".join(
        f'<col style="width:{_mm(c["width_mm"])}">' if c.get("width_mm") else "<col>" for c in cols
    )
    head = ""
    if el.get("show_header", True):
        head = "<thead><tr>" + "".join(
            f'<th style="text-align:{c["align"]}">{escape(c["label"])}</th>' for c in cols
        ) + "</tr></thead>"
    body = "".join(
        "<tr>" + "".join(
            f'<td style="text-align:{c["align"]}">'
            f'{escape(format_value(row.get(c["key"]), c["data_type"], c.get("format")))}</td>'
            for c in cols
        ) + "</tr>"
        for row in rows
    )
    return (
        f'<style>{"".join(css)}</style>'
        f'<div class="el el-table" id="el-{el["id"]}" style="{_box_css(el)}">'
        f"<table><colgroup>{colgroup}</colgroup>{head}<tbody>{body}</tbody></table></div>"
    )


RENDERERS = {"text": _text, "image": _image, "shape": _shape, "qrcode": _qrcode, "table": _table}


def build_html(layout: dict, data: dict, *, title: str = "document") -> str:
    page = layout["page"]
    w, h = _mm(page["width_mm"]), _mm(page["height_mm"])

    bg = f"background-color:{page.get('background_color') or '#ffffff'};"
    if page.get("background_asset_id"):
        bg += f"background-image:url('asset://{page['background_asset_id']}');background-size:100% 100%;background-repeat:no-repeat;"

    elements = sorted(layout["elements"], key=lambda e: e.get("z", 0))
    body = "".join(RENDERERS[el["type"]](el, data) for el in elements)

    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>{escape(title)}</title>
<style>
@page {{ size: {w} {h}; margin: 0; }}
html, body {{ margin: 0; padding: 0; }}
body {{ font-family: {_font_stack('Noto Sans')}; }}
.page {{ position: relative; width: {w}; height: {h}; overflow: hidden; {bg} }}
.el {{ position: absolute; overflow: hidden; box-sizing: border-box; transform-origin: center center; }}
.el img {{ display: block; width: 100%; height: 100%; }}
.txt {{ overflow-wrap: break-word; word-wrap: break-word; }}
</style></head>
<body><div class="page">{body}</div></body></html>"""
