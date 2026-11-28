"""Render a layout + data to PDF, PNG or JPG bytes."""

import io

import pypdfium2 as pdfium
from django.conf import settings
from PIL import Image
from weasyprint import HTML

from .fetcher import AssetLoader, SafeURLFetcher
from .html_builder import build_html

FORMATS = {
    "pdf": ("application/pdf", "pdf"),
    "png": ("image/png", "png"),
    "jpg": ("image/jpeg", "jpg"),
}
FORMAT_ALIASES = {"jpeg": "jpg"}


def normalise_format(value: str | None, default: str = "pdf") -> str | None:
    """Return a key of FORMATS, or None when the value is not supported."""
    fmt = (value or default).strip().lower()
    fmt = FORMAT_ALIASES.get(fmt, fmt)
    return fmt if fmt in FORMATS else None


def render_pdf(layout: dict, data: dict, load_asset: AssetLoader, *, title: str = "document") -> bytes:
    html = build_html(layout, data, title=title)
    return HTML(string=html, url_fetcher=SafeURLFetcher(load_asset)).write_pdf()


def pdf_to_image(pdf_bytes: bytes, fmt: str, dpi: int) -> bytes:
    """Rasterise page 1 of a PDF to PNG/JPG."""
    doc = pdfium.PdfDocument(pdf_bytes)
    try:
        page = doc[0]
        bitmap = page.render(scale=dpi / 72)
        img = bitmap.to_pil()
        page.close()
    finally:
        doc.close()

    buf = io.BytesIO()
    if fmt == "png":
        img.save(buf, "PNG", optimize=True, dpi=(dpi, dpi))
    else:
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            background = Image.new("RGB", img.size, "white")
            background.paste(img, mask=img.getchannel("A"))
            img = background
        elif img.mode != "RGB":
            img = img.convert("RGB")
        img.save(buf, "JPEG", quality=90, optimize=True, dpi=(dpi, dpi))
    return buf.getvalue()


def clamp_dpi(value) -> int:
    try:
        dpi = int(value)
    except (TypeError, ValueError):
        dpi = settings.IMAGE_OUTPUT_DEFAULT_DPI
    return max(72, min(dpi, settings.IMAGE_OUTPUT_MAX_DPI))


def render(layout: dict, data: dict, load_asset: AssetLoader, *, fmt: str = "pdf",
           dpi: int | None = None, title: str = "document") -> tuple[bytes, str]:
    """Return (content_bytes, content_type)."""
    pdf = render_pdf(layout, data, load_asset, title=title)
    content_type, _ = FORMATS[fmt]
    if fmt == "pdf":
        return pdf, content_type
    return pdf_to_image(pdf, fmt, clamp_dpi(dpi)), content_type
