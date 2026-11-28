"""Turn validated values into display strings."""

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

CURRENCY_SYMBOLS = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£", "AED": "AED ", "JPY": "¥"}


def _group_international(int_part: str) -> str:
    return f"{int(int_part):,}"


def _group_indian(int_part: str) -> str:
    # 12345678 -> 1,23,45,678
    if len(int_part) <= 3:
        return int_part
    head, tail = int_part[:-3], int_part[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups) + "," + tail


def format_number(value: Decimal, fmt: dict | None = None, *, currency: bool = False) -> str:
    fmt = fmt or {}
    decimals = fmt.get("decimals", 2 if currency else None)
    if decimals is not None:
        value = value.quantize(Decimal(1).scaleb(-int(decimals)), rounding=ROUND_HALF_UP)
        text = f"{value:f}"
    else:
        text = format(value.normalize(), "f")

    negative = text.startswith("-")
    text = text.lstrip("-")
    int_part, _, frac = text.partition(".")

    grouping = fmt.get("grouping", "indian" if fmt.get("currency") == "INR" else "international")
    if grouping == "indian":
        int_part = _group_indian(int_part)
    elif grouping == "international":
        int_part = _group_international(int_part)
    # grouping == "none": leave as is

    out = int_part + (f".{frac}" if frac else "")
    if currency:
        code = fmt.get("currency", "INR")
        out = CURRENCY_SYMBOLS.get(code, f"{code} ") + out
    return f"-{out}" if negative else out


def format_date(value: date, fmt: dict | None = None) -> str:
    pattern = (fmt or {}).get("pattern", "%d-%m-%Y")
    return value.strftime(pattern)


def format_value(value, data_type: str, fmt: dict | None = None) -> str:
    """Format a cleaned value (see payload.coerce) for display."""
    if value is None:
        return ""
    if data_type == "number":
        return format_number(value, fmt)
    if data_type == "currency":
        return format_number(value, fmt, currency=True)
    if data_type == "date" and isinstance(value, (date, datetime)):
        return format_date(value, fmt)
    return str(value)
