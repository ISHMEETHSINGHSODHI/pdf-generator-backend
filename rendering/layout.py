"""Template layout schema: validation + normalisation.

A layout is the JSON saved by the template designer:

    {
      "page": {"size": "A4", "orientation": "portrait",
               "width_mm": 210, "height_mm": 297,           # filled in for named sizes
               "background_color": "#ffffff",               # optional
               "background_asset_id": "<uuid>"},             # optional
      "elements": [ {...}, ... ]
    }

Every element has: id, type, x, y, w, h (mm, from the page's top-left), and
optionally z (stacking) and rotation (degrees).

    type     mode               extra keys
    -------  -----------------  -------------------------------------------
    text     static | variable  static: content   variable: key, data_type,
                                required, default, max_length, format
    image    static | variable  static: asset_id  variable: key, required;  fit
    table    variable           key, required, max_rows, columns[]
    shape    static             shape (rect|line|ellipse)
    qrcode   static | variable  static: content   variable: key, required

The validator is the security boundary for the HTML builder: once a layout
passes, every style value is a known-safe primitive (numbers, enums, #hex
colours, whitelisted font names), so it can be put into CSS verbatim.
"""

import re
import uuid
from copy import deepcopy

from django.conf import settings

from . import page_sizes

ELEMENT_TYPES = ("text", "image", "table", "shape", "qrcode")
TEXT_DATA_TYPES = ("string", "number", "currency", "date")
COLUMN_DATA_TYPES = TEXT_DATA_TYPES
SHAPES = ("rect", "line", "ellipse")
FITS = ("contain", "cover", "fill")
ALIGNS = ("left", "center", "right", "justify")
VALIGNS = ("top", "middle", "bottom")
OVERFLOWS = ("wrap", "clip", "shrink")
GROUPINGS = ("international", "indian", "none")

# Value checks for variable text fields (data_type "string"). Each entry:
# regex the normalised value must match, normaliser, human hint, sample value.
VALIDATORS = {
    "epic": {
        # letters + digits (both present), 4-20 chars; no spaces or symbols
        "regex": r"^(?=.*[A-Z])(?=.*[0-9])[A-Z0-9]{4,20}$",
        "normalise": "upper",
        "hint": "EPIC number: letters and digits only, e.g. PBA2405355",
        "sample": "PBA2405355",
    },
}
VALIDATE_AS = ("none", *VALIDATORS)

# Query/body parameters used by the generate API itself; they can't be field keys.
RESERVED_KEYS = {"format", "dpi", "file_name", "data", "inline"}

KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,49}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
ELEMENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

MAX_ELEMENTS = 300
MAX_STATIC_TEXT = 5000
MAX_TEXT_LENGTH = 5000
POS_TOLERANCE_MM = 0.01


class LayoutError(Exception):
    def __init__(self, errors: dict[str, list[str]]):
        super().__init__("Invalid layout")
        self.errors = errors


class _Collector:
    def __init__(self):
        self.errors: dict[str, list[str]] = {}

    def add(self, path: str, msg: str):
        self.errors.setdefault(path, []).append(msg)


# ── small typed readers ─────────────────────────────────────────────────────

def _num(c, path, value, lo, hi, *, required=True, default=None):
    if value is None:
        if required:
            c.add(path, "This field is required.")
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        c.add(path, "Must be a number.")
        return default
    if not (lo <= value <= hi):
        c.add(path, f"Must be between {lo} and {hi}.")
        return default
    return round(float(value), 3)


def _int(c, path, value, lo, hi, default):
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        c.add(path, "Must be an integer.")
        return default
    if not (lo <= value <= hi):
        c.add(path, f"Must be between {lo} and {hi}.")
        return default
    return value


def _enum(c, path, value, choices, default=None):
    if value is None:
        if default is None:
            c.add(path, "This field is required.")
        return default
    if value not in choices:
        c.add(path, f"Must be one of: {', '.join(choices)}.")
        return default
    return value


def _bool(c, path, value, default=False):
    if value is None:
        return default
    if not isinstance(value, bool):
        c.add(path, "Must be true or false.")
        return default
    return value


def _color(c, path, value, default=None):
    if value is None or value == "":
        return default
    if not isinstance(value, str) or not COLOR_RE.match(value):
        c.add(path, "Must be a colour like #1a2b3c.")
        return default
    return value.lower()


def _str(c, path, value, max_len, *, required=False, default=""):
    if value is None:
        if required:
            c.add(path, "This field is required.")
        return default
    if not isinstance(value, str):
        c.add(path, "Must be a string.")
        return default
    if len(value) > max_len:
        c.add(path, f"Must be at most {max_len} characters.")
        return default
    return value


def _uuid(c, path, value, *, required=True):
    if not value:
        if required:
            c.add(path, "This field is required.")
        return None
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        c.add(path, "Must be a valid asset id.")
        return None


def _key(c, path, value, seen: set):
    if not isinstance(value, str) or not KEY_RE.match(value):
        c.add(path, "Must start with a lowercase letter and contain only a-z, 0-9 and _ (max 50).")
        return None
    if value in RESERVED_KEYS:
        c.add(path, f"'{value}' is reserved, choose another key.")
        return None
    if value in seen:
        c.add(path, f"Duplicate field key '{value}'.")
        return None
    seen.add(value)
    return value


# ── style blocks ────────────────────────────────────────────────────────────

def _text_style(c, path, s):
    s = s or {}
    if not isinstance(s, dict):
        c.add(path, "Must be an object.")
        s = {}
    fonts = settings.PDF_FONTS
    return {
        "font_family": _enum(c, f"{path}.font_family", s.get("font_family"), fonts, settings.PDF_DEFAULT_FONT),
        "font_size": _num(c, f"{path}.font_size", s.get("font_size"), 4, 200, required=False, default=11),
        "min_font_size": _num(c, f"{path}.min_font_size", s.get("min_font_size"), 4, 200, required=False, default=6),
        "bold": _bool(c, f"{path}.bold", s.get("bold")),
        "italic": _bool(c, f"{path}.italic", s.get("italic")),
        "underline": _bool(c, f"{path}.underline", s.get("underline")),
        "uppercase": _bool(c, f"{path}.uppercase", s.get("uppercase")),
        "color": _color(c, f"{path}.color", s.get("color"), "#000000"),
        "background_color": _color(c, f"{path}.background_color", s.get("background_color")),
        "align": _enum(c, f"{path}.align", s.get("align"), ALIGNS, "left"),
        "valign": _enum(c, f"{path}.valign", s.get("valign"), VALIGNS, "top"),
        "line_height": _num(c, f"{path}.line_height", s.get("line_height"), 0.8, 3, required=False, default=1.2),
        "letter_spacing": _num(c, f"{path}.letter_spacing", s.get("letter_spacing"), -2, 20, required=False, default=0),
        "overflow": _enum(c, f"{path}.overflow", s.get("overflow"), OVERFLOWS, "wrap"),
        "padding_mm": _num(c, f"{path}.padding_mm", s.get("padding_mm"), 0, 50, required=False, default=0),
        "border_color": _color(c, f"{path}.border_color", s.get("border_color")),
        "border_width_mm": _num(c, f"{path}.border_width_mm", s.get("border_width_mm"), 0, 10, required=False, default=0),
    }


def _table_style(c, path, s):
    base = _text_style(c, path, s)
    s = s if isinstance(s, dict) else {}
    base.update({
        "font_size": _num(c, f"{path}.font_size", s.get("font_size"), 4, 72, required=False, default=9),
        "header_bold": _bool(c, f"{path}.header_bold", s.get("header_bold"), True),
        "header_color": _color(c, f"{path}.header_color", s.get("header_color"), "#000000"),
        "header_background": _color(c, f"{path}.header_background", s.get("header_background"), "#eeeeee"),
        "border_color": _color(c, f"{path}.border_color", s.get("border_color"), "#999999"),
        "border_width_mm": _num(c, f"{path}.border_width_mm", s.get("border_width_mm"), 0, 5, required=False, default=0.2),
        "cell_padding_mm": _num(c, f"{path}.cell_padding_mm", s.get("cell_padding_mm"), 0, 10, required=False, default=1),
        "stripe_color": _color(c, f"{path}.stripe_color", s.get("stripe_color")),
    })
    return base


def _shape_style(c, path, s):
    s = s or {}
    if not isinstance(s, dict):
        c.add(path, "Must be an object.")
        s = {}
    return {
        "fill_color": _color(c, f"{path}.fill_color", s.get("fill_color")),
        "border_color": _color(c, f"{path}.border_color", s.get("border_color"), "#000000"),
        "border_width_mm": _num(c, f"{path}.border_width_mm", s.get("border_width_mm"), 0, 20, required=False, default=0.3),
        "radius_mm": _num(c, f"{path}.radius_mm", s.get("radius_mm"), 0, 500, required=False, default=0),
    }


def _qr_style(c, path, s):
    s = s or {}
    if not isinstance(s, dict):
        c.add(path, "Must be an object.")
        s = {}
    return {
        "color": _color(c, f"{path}.color", s.get("color"), "#000000"),
        "background_color": _color(c, f"{path}.background_color", s.get("background_color"), "#ffffff"),
        "error_correction": _enum(c, f"{path}.error_correction", s.get("error_correction"), ("l", "m", "q", "h"), "m"),
    }


def _format_block(c, path, f, data_type):
    if f is None:
        return {}
    if not isinstance(f, dict):
        c.add(path, "Must be an object.")
        return {}
    out = {}
    if data_type in ("number", "currency"):
        if "decimals" in f:
            out["decimals"] = _int(c, f"{path}.decimals", f.get("decimals"), 0, 6, 2)
        if "grouping" in f:
            out["grouping"] = _enum(c, f"{path}.grouping", f.get("grouping"), GROUPINGS, "international")
        if data_type == "currency":
            cur = _str(c, f"{path}.currency", f.get("currency"), 3, default="INR")
            if cur and not re.fullmatch(r"[A-Z]{3}", cur):
                c.add(f"{path}.currency", "Must be a 3-letter currency code, e.g. INR.")
            out["currency"] = cur or "INR"
    elif data_type == "date":
        if "pattern" in f:
            out["pattern"] = _str(c, f"{path}.pattern", f.get("pattern"), 50, default="%d-%m-%Y")
    return out


# ── elements ────────────────────────────────────────────────────────────────

def _element(c, i, el, page_w, page_h, seen_ids, seen_keys):
    p = f"elements[{i}]"
    if not isinstance(el, dict):
        c.add(p, "Must be an object.")
        return None

    el_id = el.get("id")
    if not isinstance(el_id, str) or not ELEMENT_ID_RE.match(el_id):
        c.add(f"{p}.id", "Must be 1-64 characters of A-Z, a-z, 0-9, _ or -.")
    elif el_id in seen_ids:
        c.add(f"{p}.id", f"Duplicate element id '{el_id}'.")
    seen_ids.add(el_id)

    t = _enum(c, f"{p}.type", el.get("type"), ELEMENT_TYPES)
    if t is None:
        return None

    out = {
        "id": el_id,
        "type": t,
        "x": _num(c, f"{p}.x", el.get("x"), 0, page_w),
        "y": _num(c, f"{p}.y", el.get("y"), 0, page_h),
        "w": _num(c, f"{p}.w", el.get("w"), 0, page_w),
        "h": _num(c, f"{p}.h", el.get("h"), 0, page_h),
        "z": _int(c, f"{p}.z", el.get("z"), -1000, 1000, 0),
        "rotation": _num(c, f"{p}.rotation", el.get("rotation"), -360, 360, required=False, default=0),
    }
    if None not in (out["x"], out["w"]) and out["x"] + out["w"] > page_w + POS_TOLERANCE_MM:
        c.add(f"{p}.w", "Element extends past the right edge of the page.")
    if None not in (out["y"], out["h"]) and out["y"] + out["h"] > page_h + POS_TOLERANCE_MM:
        c.add(f"{p}.h", "Element extends past the bottom edge of the page.")
    if out["w"] == 0 and t != "shape":
        c.add(f"{p}.w", "Width must be greater than 0.")
    if out["h"] == 0 and t != "shape":
        c.add(f"{p}.h", "Height must be greater than 0.")
    if "label" in el:
        out["label"] = _str(c, f"{p}.label", el.get("label"), 100)

    if t == "text":
        mode = out["mode"] = _enum(c, f"{p}.mode", el.get("mode"), ("static", "variable"))
        out["style"] = _text_style(c, f"{p}.style", el.get("style"))
        if mode == "static":
            out["content"] = _str(c, f"{p}.content", el.get("content"), MAX_STATIC_TEXT)
        elif mode == "variable":
            out["key"] = _key(c, f"{p}.key", el.get("key"), seen_keys)
            dt = out["data_type"] = _enum(c, f"{p}.data_type", el.get("data_type"), TEXT_DATA_TYPES, "string")
            out["required"] = _bool(c, f"{p}.required", el.get("required"))
            out["max_length"] = _int(c, f"{p}.max_length", el.get("max_length"), 1, MAX_TEXT_LENGTH, 500)
            default = el.get("default")
            if default is not None and not isinstance(default, (str, int, float)):
                c.add(f"{p}.default", "Must be a string or number.")
                default = None
            out["default"] = default
            out["format"] = _format_block(c, f"{p}.format", el.get("format"), dt)
            va = _enum(c, f"{p}.validate_as", el.get("validate_as"), VALIDATE_AS, "none")
            if va != "none" and dt != "string":
                c.add(f"{p}.validate_as", "Format checks only apply to text (string) fields.")
                va = "none"
            out["validate_as"] = va

    elif t == "image":
        mode = out["mode"] = _enum(c, f"{p}.mode", el.get("mode"), ("static", "variable"))
        out["fit"] = _enum(c, f"{p}.fit", el.get("fit"), FITS, "contain")
        out["opacity"] = _num(c, f"{p}.opacity", el.get("opacity"), 0, 1, required=False, default=1)
        if mode == "static":
            out["asset_id"] = _uuid(c, f"{p}.asset_id", el.get("asset_id"))
        elif mode == "variable":
            out["key"] = _key(c, f"{p}.key", el.get("key"), seen_keys)
            out["required"] = _bool(c, f"{p}.required", el.get("required"))

    elif t == "table":
        if el.get("mode", "variable") != "variable":
            c.add(f"{p}.mode", "Tables are always variable.")
        out["mode"] = "variable"
        out["key"] = _key(c, f"{p}.key", el.get("key"), seen_keys)
        out["required"] = _bool(c, f"{p}.required", el.get("required"))
        out["max_rows"] = _int(c, f"{p}.max_rows", el.get("max_rows"), 1, 500, 20)
        out["show_header"] = _bool(c, f"{p}.show_header", el.get("show_header"), True)
        out["style"] = _table_style(c, f"{p}.style", el.get("style"))
        cols = el.get("columns")
        if not isinstance(cols, list) or not (1 <= len(cols) <= 20):
            c.add(f"{p}.columns", "Must be a list of 1-20 columns.")
            cols = []
        col_keys: set = set()
        out["columns"] = []
        for j, col in enumerate(cols):
            cp = f"{p}.columns[{j}]"
            if not isinstance(col, dict):
                c.add(cp, "Must be an object.")
                continue
            ck = col.get("key")
            if not isinstance(ck, str) or not KEY_RE.match(ck):
                c.add(f"{cp}.key", "Must start with a lowercase letter and contain only a-z, 0-9 and _.")
            elif ck in col_keys:
                c.add(f"{cp}.key", f"Duplicate column key '{ck}'.")
            col_keys.add(ck)
            cdt = _enum(c, f"{cp}.data_type", col.get("data_type"), COLUMN_DATA_TYPES, "string")
            out["columns"].append({
                "key": ck,
                "label": _str(c, f"{cp}.label", col.get("label"), 100, default=str(ck)),
                "width_mm": _num(c, f"{cp}.width_mm", col.get("width_mm"), 1, page_w, required=False, default=None),
                "data_type": cdt,
                "align": _enum(c, f"{cp}.align", col.get("align"), ALIGNS,
                               "right" if cdt in ("number", "currency") else "left"),
                "max_length": _int(c, f"{cp}.max_length", col.get("max_length"), 1, 1000, 200),
                "format": _format_block(c, f"{cp}.format", col.get("format"), cdt),
            })

    elif t == "shape":
        if el.get("mode", "static") != "static":
            c.add(f"{p}.mode", "Shapes are always static.")
        out["mode"] = "static"
        out["shape"] = _enum(c, f"{p}.shape", el.get("shape"), SHAPES, "rect")
        out["style"] = _shape_style(c, f"{p}.style", el.get("style"))

    elif t == "qrcode":
        mode = out["mode"] = _enum(c, f"{p}.mode", el.get("mode"), ("static", "variable"))
        out["style"] = _qr_style(c, f"{p}.style", el.get("style"))
        if mode == "static":
            out["content"] = _str(c, f"{p}.content", el.get("content"), 2000, required=True)
        elif mode == "variable":
            out["key"] = _key(c, f"{p}.key", el.get("key"), seen_keys)
            out["required"] = _bool(c, f"{p}.required", el.get("required"))
            out["max_length"] = _int(c, f"{p}.max_length", el.get("max_length"), 1, 2000, 1000)
            out["data_type"] = "string"

    return out


def validate_layout(layout) -> dict:
    """Validate and normalise a layout. Returns a new dict; raises LayoutError."""
    c = _Collector()
    if not isinstance(layout, dict):
        raise LayoutError({"layout": ["Must be an object."]})

    page_in = layout.get("page")
    if not isinstance(page_in, dict):
        raise LayoutError({"page": ["This field is required."]})

    size = page_in.get("size")
    size = size.upper() if isinstance(size, str) else size
    size = _enum(c, "page.size", size, (*page_sizes.PAGE_SIZES_MM, page_sizes.CUSTOM))
    orientation = _enum(c, "page.orientation", page_in.get("orientation"), page_sizes.ORIENTATIONS, "portrait")
    if size is None:
        raise LayoutError(c.errors)

    custom = None
    if size == page_sizes.CUSTOM:
        lo, hi = page_sizes.CUSTOM_MIN_MM, page_sizes.CUSTOM_MAX_MM
        cw = _num(c, "page.width_mm", page_in.get("width_mm"), lo, hi)
        ch = _num(c, "page.height_mm", page_in.get("height_mm"), lo, hi)
        if cw is None or ch is None:
            raise LayoutError(c.errors)
        custom = (cw, ch)
    page_w, page_h = page_sizes.resolve(size, orientation, custom)

    page = {
        "size": size,
        "orientation": orientation,
        "width_mm": page_w,
        "height_mm": page_h,
        "background_color": _color(c, "page.background_color", page_in.get("background_color"), "#ffffff"),
        "background_asset_id": _uuid(c, "page.background_asset_id", page_in.get("background_asset_id"), required=False),
    }

    elements_in = layout.get("elements", [])
    if not isinstance(elements_in, list):
        c.add("elements", "Must be a list.")
        elements_in = []
    if len(elements_in) > MAX_ELEMENTS:
        c.add("elements", f"At most {MAX_ELEMENTS} elements are allowed.")
        elements_in = elements_in[:MAX_ELEMENTS]

    seen_ids: set = set()
    seen_keys: set = set()
    elements = []
    for i, el in enumerate(elements_in):
        norm = _element(c, i, el, page_w, page_h, seen_ids, seen_keys)
        if norm is not None:
            elements.append(norm)

    if c.errors:
        raise LayoutError(c.errors)
    return {"page": page, "elements": elements}


# ── helpers used by views / payload validation ──────────────────────────────

def variable_fields(layout: dict) -> list[dict]:
    return [e for e in layout.get("elements", []) if e.get("mode") == "variable" and e.get("key")]


def referenced_asset_ids(layout: dict) -> set[str]:
    ids = {e["asset_id"] for e in layout.get("elements", []) if e.get("type") == "image" and e.get("asset_id")}
    bg = (layout.get("page") or {}).get("background_asset_id")
    if bg:
        ids.add(bg)
    return ids


def fields_schema(layout: dict) -> list[dict]:
    """Public description of the variable fields (used for the schema endpoint)."""
    out = []
    for e in variable_fields(layout):
        if e["type"] == "image":
            dt = "image"
        elif e["type"] == "table":
            dt = "list"
        else:
            dt = e.get("data_type", "string")
        item = {"key": e["key"], "element_type": e["type"], "data_type": dt, "required": e.get("required", False)}
        if e.get("label"):
            item["label"] = e["label"]
        if e.get("default") not in (None, ""):
            item["default"] = e["default"]
        if e.get("max_length"):
            item["max_length"] = e["max_length"]
        if e.get("validate_as", "none") != "none":
            item["validate_as"] = e["validate_as"]
            item["hint"] = VALIDATORS[e["validate_as"]]["hint"]
        if e["type"] == "table":
            item["max_rows"] = e["max_rows"]
            item["columns"] = [{"key": col["key"], "label": col["label"], "data_type": col["data_type"]}
                               for col in e["columns"]]
        out.append(item)
    return out


def copy_layout(layout: dict) -> dict:
    return deepcopy(layout)
