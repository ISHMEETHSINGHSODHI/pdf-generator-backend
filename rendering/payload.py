"""Validate incoming generate/preview data against a layout's variable fields.

Values may arrive as JSON (typed) or as URL query parameters (always
strings), so every coercion accepts both. Tables passed via the query string
must be JSON-encoded:  ?items=[{"name":"Plan A","qty":1}]
"""

import base64
import binascii
import io
import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache

from django.conf import settings
from PIL import Image

from .layout import VALIDATORS, variable_fields

DATA_URI_RE = re.compile(r"^data:image/(png|jpe?g|webp|gif);base64,(?P<b64>[A-Za-z0-9+/=\s]+)$", re.S)
ALLOWED_IMAGE_FORMATS = {"PNG", "JPEG", "WEBP", "GIF"}
DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y")


class FieldError(ValueError):
    pass


# ── coercion ────────────────────────────────────────────────────────────────

def _coerce_string(value, max_length: int) -> str:
    if isinstance(value, (dict, list)):
        raise FieldError("Must be text, not an object or list.")
    if isinstance(value, bool):
        value = "true" if value else "false"
    s = str(value)
    if len(s) > max_length:
        raise FieldError(f"Must be at most {max_length} characters.")
    return s


def _coerce_number(value) -> Decimal:
    if isinstance(value, bool) or isinstance(value, (dict, list)):
        raise FieldError("Must be a number.")
    try:
        d = Decimal(str(value).strip().replace(",", ""))
    except InvalidOperation:
        raise FieldError("Must be a number.") from None
    if not d.is_finite():
        raise FieldError("Must be a finite number.")
    if abs(d) >= Decimal("1e15"):
        raise FieldError("Number is too large.")
    return d


def _coerce_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(s).date()
    except ValueError:
        raise FieldError("Must be a date (YYYY-MM-DD or DD-MM-YYYY).") from None


def _coerce_image(value) -> str:
    if not isinstance(value, str):
        raise FieldError("Must be a base64 data URI string.")
    m = DATA_URI_RE.match(value.strip())
    if not m:
        raise FieldError("Must be a base64 data URI, e.g. data:image/png;base64,....")
    try:
        # In a query string an unencoded "+" arrives as a space, so turn spaces
        # back into "+" and drop only line breaks/tabs.
        b64 = re.sub(r"[\r\n\t]+", "", m["b64"]).replace(" ", "+")
        raw = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise FieldError("Invalid base64 data.") from None
    if len(raw) > settings.VARIABLE_IMAGE_MAX_BYTES:
        raise FieldError(f"Image must be at most {settings.VARIABLE_IMAGE_MAX_BYTES // 1024} KB.")
    try:
        with Image.open(io.BytesIO(raw)) as img:
            fmt = img.format
            if img.width * img.height > settings.ASSET_MAX_PIXELS:
                raise FieldError("Image dimensions are too large.")
            img.verify()
    except FieldError:
        raise
    except Exception:
        raise FieldError("Not a valid image.") from None
    if fmt not in ALLOWED_IMAGE_FORMATS:
        raise FieldError("Image must be PNG, JPEG, WEBP or GIF.")
    mime = "jpeg" if fmt == "JPEG" else fmt.lower()
    return f"data:image/{mime};base64,{base64.b64encode(raw).decode()}"


def apply_validator(value: str, name: str | None) -> str:
    """Normalise + check a text value against a named validator (layout.VALIDATORS)."""
    rule = VALIDATORS.get(name or "none")
    if not rule:
        return value
    v = value.strip()
    if rule.get("normalise") == "upper":
        v = v.upper()
    if not re.match(rule["regex"], v):
        raise FieldError(f"Must be a valid {rule['hint']}.")
    return v


def coerce(value, data_type: str, *, max_length: int = 500):
    if data_type in ("number", "currency"):
        return _coerce_number(value)
    if data_type == "date":
        return _coerce_date(value)
    if data_type == "image":
        return _coerce_image(value)
    return _coerce_string(value, max_length)


def _coerce_table(value, el, errors, key):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            raise FieldError("Must be a list of rows (JSON-encode it when sent as a query parameter).") from None
    if not isinstance(value, list):
        raise FieldError("Must be a list of rows.")
    if len(value) > el["max_rows"]:
        raise FieldError(f"At most {el['max_rows']} rows are allowed.")
    rows = []
    for i, row in enumerate(value):
        if not isinstance(row, dict):
            errors[f"{key}.{i}"] = ["Each row must be an object."]
            continue
        clean = {}
        for col in el["columns"]:
            cell = row.get(col["key"])
            if cell in (None, ""):
                clean[col["key"]] = None
                continue
            try:
                clean[col["key"]] = coerce(cell, col["data_type"], max_length=col.get("max_length", 200))
            except FieldError as e:
                errors[f"{key}.{i}.{col['key']}"] = [str(e)]
        rows.append(clean)
    return rows


# ── sample data (preview / schema docs) ─────────────────────────────────────

@lru_cache(maxsize=1)
def _placeholder_image() -> str:
    img = Image.new("RGB", (240, 120), "#d0d4da")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _sample_scalar(data_type, label):
    if data_type == "number":
        return 42
    if data_type == "currency":
        return 12500.5
    if data_type == "date":
        return date.today().isoformat()
    return label


def sample_value(el: dict, *, for_docs: bool = False):
    if el.get("default") not in (None, ""):
        return el["default"]
    t = el["type"]
    if t == "image":
        return "data:image/png;base64,..." if for_docs else _placeholder_image()
    if t == "qrcode":
        return "https://example.com/verify/123"
    if t == "table":
        return [
            {c["key"]: _sample_scalar(c["data_type"], f"{c['label']} {i}") for c in el["columns"]}
            for i in range(1, min(3, el["max_rows"]) + 1)
        ]
    if el.get("validate_as", "none") in VALIDATORS:
        return VALIDATORS[el["validate_as"]]["sample"]
    return _sample_scalar(el.get("data_type", "string"), el.get("label") or el["key"].replace("_", " ").title())


def sample_data(layout: dict, *, for_docs: bool = False) -> dict:
    return {el["key"]: sample_value(el, for_docs=for_docs) for el in variable_fields(layout)}


# ── main entry point ────────────────────────────────────────────────────────

def validate_payload(layout: dict, data: dict, *, fill_samples: bool = False):
    """Return (clean_data, errors, warnings).

    - errors: {field_path: [messages]}; non-empty means don't render.
    - fill_samples: used by preview; missing fields get sample values instead
      of "required" errors.
    """
    if not isinstance(data, dict):
        return {}, {"data": ["Must be an object."]}, []

    clean, errors = {}, {}
    known = set()
    for el in variable_fields(layout):
        key = el["key"]
        known.add(key)
        value = data.get(key)
        if value in (None, "", []):
            if el.get("default") not in (None, ""):
                value = el["default"]
            elif fill_samples:
                value = sample_value(el)
            elif el.get("required"):
                errors[key] = ["This field is required."]
                continue
            else:
                continue
        try:
            if el["type"] == "table":
                clean[key] = _coerce_table(value, el, errors, key)
            elif el["type"] == "image":
                clean[key] = coerce(value, "image")
            else:
                v = coerce(value, el.get("data_type", "string"), max_length=el.get("max_length", 500))
                if el["type"] == "text" and el.get("validate_as", "none") != "none":
                    v = apply_validator(v, el["validate_as"])
                clean[key] = v
        except FieldError as e:
            errors[key] = [str(e)]

    unknown = sorted(k for k in data if k not in known)
    warnings = [f"Ignored unknown field(s): {', '.join(unknown)}"] if unknown else []
    return clean, errors, warnings
