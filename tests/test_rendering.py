import base64
import io
from decimal import Decimal

from django.test import SimpleTestCase
from PIL import Image
from pypdf import PdfReader

from rendering.formatting import format_number
from rendering.html_builder import build_html
from rendering.layout import LayoutError, validate_layout
from rendering.payload import validate_payload
from rendering.pdf import render


def text_el(**kw):
    base = {"id": "t1", "type": "text", "mode": "variable", "key": "name", "x": 10, "y": 10, "w": 50, "h": 10}
    base.update(kw)
    return base


def layout(*elements, size="A4", orientation="portrait"):
    return validate_layout({"page": {"size": size, "orientation": orientation}, "elements": list(elements)})


def png_data_uri(w=20, h=10):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), "red").save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


class LayoutValidationTests(SimpleTestCase):
    def test_named_size_fills_dimensions(self):
        lay = layout(size="a5", orientation="landscape")
        self.assertEqual((lay["page"]["width_mm"], lay["page"]["height_mm"]), (210.0, 148.0))

    def test_custom_size(self):
        lay = validate_layout({"page": {"size": "CUSTOM", "width_mm": 100, "height_mm": 50}, "elements": []})
        self.assertEqual((lay["page"]["width_mm"], lay["page"]["height_mm"]), (50.0, 100.0))

    def test_element_outside_page(self):
        with self.assertRaises(LayoutError) as ctx:
            layout(text_el(x=200, w=50))
        self.assertIn("elements[0].w", ctx.exception.errors)

    def test_duplicate_and_reserved_keys(self):
        with self.assertRaises(LayoutError) as ctx:
            layout(text_el(), text_el(id="t2"), text_el(id="t3", key="format"))
        errs = ctx.exception.errors
        self.assertIn("Duplicate field key", errs["elements[1].key"][0])
        self.assertIn("reserved", errs["elements[2].key"][0])

    def test_style_injection_rejected(self):
        with self.assertRaises(LayoutError) as ctx:
            layout(text_el(style={"color": "red;background:url(http://evil)", "font_family": "Comic</style>"}))
        errs = ctx.exception.errors
        self.assertIn("elements[0].style.color", errs)
        self.assertIn("elements[0].style.font_family", errs)

    def test_static_image_needs_asset(self):
        with self.assertRaises(LayoutError):
            layout({"id": "i", "type": "image", "mode": "static", "x": 0, "y": 0, "w": 10, "h": 10})


class PayloadTests(SimpleTestCase):
    def setUp(self):
        self.lay = layout(
            text_el(required=True),
            text_el(id="a", key="amount", data_type="currency", format={"currency": "INR"}),
            text_el(id="d", key="dob", data_type="date"),
            {"id": "s", "type": "image", "mode": "variable", "key": "sign", "x": 0, "y": 0, "w": 10, "h": 10},
            {"id": "tb", "type": "table", "key": "items", "max_rows": 2, "x": 0, "y": 50, "w": 100, "h": 40,
             "columns": [{"key": "n", "label": "N"}, {"key": "q", "label": "Q", "data_type": "number"}]},
        )

    def test_query_string_values_are_coerced(self):
        clean, errors, _ = validate_payload(self.lay, {
            "name": "Rahul", "amount": "1,250.5", "dob": "27-11-2026", "items": '[{"n":"A","q":"2"}]',
        })
        self.assertEqual(errors, {})
        self.assertEqual(clean["amount"], Decimal("1250.5"))
        self.assertEqual(clean["dob"].isoformat(), "2026-11-27")
        self.assertEqual(clean["items"][0]["q"], Decimal("2"))

    def test_errors(self):
        _, errors, _ = validate_payload(self.lay, {
            "amount": "abc", "dob": "31/02/2026", "sign": "http://x/a.png",
            "items": [{"n": "a", "q": "x"}, {}, {}],
        })
        self.assertEqual(errors["name"], ["This field is required."])
        self.assertIn("amount", errors)
        self.assertIn("dob", errors)
        self.assertIn("data URI", errors["sign"][0])
        self.assertIn("At most 2 rows", errors["items"][0])

    def test_image_and_nan(self):
        _, errors, _ = validate_payload(self.lay, {"name": "x", "sign": png_data_uri(), "amount": "NaN"})
        self.assertNotIn("sign", errors)
        self.assertIn("amount", errors)

    def test_image_from_query_string_with_plus_as_space(self):
        uri = png_data_uri(37, 23)
        self.assertIn("+", uri)  # make sure the case is exercised
        clean, errors, _ = validate_payload(self.lay, {"name": "x", "sign": uri.replace("+", " ")})
        self.assertNotIn("sign", errors)
        self.assertEqual(clean["sign"], uri)

    def test_fake_image_rejected(self):
        bogus = "data:image/png;base64," + base64.b64encode(b"not an image").decode()
        _, errors, _ = validate_payload(self.lay, {"name": "x", "sign": bogus})
        self.assertEqual(errors["sign"], ["Not a valid image."])

    def test_unknown_fields_warn(self):
        _, _, warnings = validate_payload(self.lay, {"name": "x", "extra": 1})
        self.assertIn("extra", warnings[0])

    def test_fill_samples(self):
        clean, errors, _ = validate_payload(self.lay, {}, fill_samples=True)
        self.assertEqual(errors, {})
        self.assertIn("name", clean)


class EpicValidationTests(SimpleTestCase):
    def setUp(self):
        self.lay = layout(text_el(key="epic_number", required=True, validate_as="epic"))

    def test_valid_and_normalised(self):
        for given in ("PBA2405355", "pba2405355", "  PbA2405355 "):
            clean, errors, _ = validate_payload(self.lay, {"epic_number": given})
            self.assertEqual(errors, {}, given)
            self.assertEqual(clean["epic_number"], "PBA2405355")
        for other in ("PB2405355", "PBAA405355", "123ABC4567", "AB12", "X1Y2Z3W4"):
            clean, errors, _ = validate_payload(self.lay, {"epic_number": other})
            self.assertEqual(errors, {}, other)

    def test_invalid(self):
        for bad in ("PBA 2405355", "PBA-2405355", "PBA/2405355", "ABCDEFGH", "1234567890", "A1", "A1" * 11):
            _, errors, _ = validate_payload(self.lay, {"epic_number": bad})
            self.assertIn("PBA2405355", errors["epic_number"][0], bad)

    def test_only_for_text_fields(self):
        with self.assertRaises(LayoutError) as ctx:
            layout(text_el(data_type="number", validate_as="epic"))
        self.assertIn("elements[0].validate_as", ctx.exception.errors)
        with self.assertRaises(LayoutError):
            layout(text_el(validate_as="aadhaar"))

    def test_sample_and_schema(self):
        from rendering.layout import fields_schema
        clean, errors, _ = validate_payload(self.lay, {}, fill_samples=True)
        self.assertEqual(clean["epic_number"], "PBA2405355")
        self.assertEqual(fields_schema(self.lay)[0]["validate_as"], "epic")


class FormattingTests(SimpleTestCase):
    def test_indian_grouping(self):
        self.assertEqual(format_number(Decimal("12345678.5"), {"currency": "INR"}, currency=True), "₹1,23,45,678.50")

    def test_international_grouping(self):
        self.assertEqual(format_number(Decimal("-1234567"), {"decimals": 0}), "-1,234,567")


class RenderTests(SimpleTestCase):
    def test_html_escapes_data(self):
        html = build_html(layout(text_el()), {"name": "<script>alert(1)</script>"})
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_pdf_page_size_and_text(self):
        lay = layout(text_el(w=120), size="A5")
        pdf, ctype = render(lay, {"name": "Hello नमस्ते"}, lambda _id: None)
        self.assertEqual(ctype, "application/pdf")
        page = PdfReader(io.BytesIO(pdf)).pages[0]
        self.assertAlmostEqual(float(page.mediabox.width), 148 / 25.4 * 72, delta=0.5)
        self.assertIn("Hello", page.extract_text())

    def test_png_and_jpg_output(self):
        lay = layout(text_el(), size="A6")
        png, ctype = render(lay, {"name": "x"}, lambda _id: None, fmt="png", dpi=100)
        self.assertEqual(ctype, "image/png")
        img = Image.open(io.BytesIO(png))
        self.assertAlmostEqual(img.width, 105 / 25.4 * 100, delta=1)  # A6 @ 100dpi
        self.assertAlmostEqual(img.height, 148 / 25.4 * 100, delta=1)
        jpg, ctype = render(lay, {"name": "x"}, lambda _id: None, fmt="jpg", dpi=72)
        self.assertEqual(Image.open(io.BytesIO(jpg)).format, "JPEG")

    def test_external_urls_blocked(self):
        requested = []

        def loader(asset_id):
            requested.append(asset_id)
            return None

        # Even if a URL got into the HTML, the fetcher refuses it.
        from weasyprint import HTML

        from rendering.fetcher import SafeURLFetcher

        fetcher = SafeURLFetcher(loader)
        for url in ("file:///etc/passwd", "http://169.254.169.254/", "https://example.com/x.png"):
            with self.assertRaises(ValueError):
                fetcher.fetch(url)
        HTML(string='<img src="file:///etc/passwd">', url_fetcher=fetcher).write_pdf()
        self.assertEqual(requested, [])
