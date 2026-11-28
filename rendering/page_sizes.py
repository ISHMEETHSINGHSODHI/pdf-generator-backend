"""Supported page sizes, in millimetres (portrait width x height)."""

PAGE_SIZES_MM = {
    "A3": (297.0, 420.0),
    "A4": (210.0, 297.0),
    "A5": (148.0, 210.0),
    "A6": (105.0, 148.0),
    "LETTER": (215.9, 279.4),
    "LEGAL": (215.9, 355.6),
}
CUSTOM = "CUSTOM"
ORIENTATIONS = ("portrait", "landscape")

CUSTOM_MIN_MM = 20.0
CUSTOM_MAX_MM = 1200.0


def resolve(size: str, orientation: str = "portrait", custom: tuple | None = None) -> tuple[float, float]:
    """Return (width_mm, height_mm) for a size + orientation.

    For CUSTOM, `custom` is the (width, height) as entered; orientation is
    applied on top so the designer can flip a custom size too.
    """
    if size == CUSTOM:
        if not custom:
            raise ValueError("Custom size needs width_mm and height_mm.")
        w, h = float(custom[0]), float(custom[1])
        w, h = min(w, h), max(w, h)
    else:
        w, h = PAGE_SIZES_MM[size]
    return (h, w) if orientation == "landscape" else (w, h)


def as_list() -> list[dict]:
    return [
        {"size": name, "width_mm": w, "height_mm": h} for name, (w, h) in PAGE_SIZES_MM.items()
    ] + [{"size": CUSTOM, "min_mm": CUSTOM_MIN_MM, "max_mm": CUSTOM_MAX_MM}]
