import io
import shutil
import tempfile
from unittest import mock

from django.core.cache import caches
from django.test import override_settings
from PIL import Image
from rest_framework.test import APITestCase

from doc_templates.models import Template, TemplateAsset
from documents.models import GeneratedDocument

TEST_CACHES = {
    "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "default"},
    "documents": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "documents"},
}
MEDIA = tempfile.mkdtemp(prefix="pdfgen-test-media-")


def png_file(name="logo.png", size=(60, 30)):
    buf = io.BytesIO()
    Image.new("RGBA", size, (255, 0, 0, 255)).save(buf, "PNG")
    buf.seek(0)
    buf.name = name
    return buf


@override_settings(CACHES=TEST_CACHES, MEDIA_ROOT=MEDIA)
class ApiTests(APITestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        caches["documents"].clear()
        caches["default"].clear()

    def upload_asset(self):
        resp = self.client.post("/api/v1/assets/", {"file": png_file()}, format="multipart")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.json()["id"]

    def create_template(self, asset_id=None, **extra):
        elements = [
            {"id": "title", "type": "text", "mode": "static", "content": "INVOICE",
             "x": 10, "y": 10, "w": 80, "h": 10},
            {"id": "name", "type": "text", "mode": "variable", "key": "customer_name", "required": True,
             "x": 10, "y": 25, "w": 80, "h": 8},
            {"id": "amt", "type": "text", "mode": "variable", "key": "amount", "data_type": "currency",
             "x": 100, "y": 25, "w": 40, "h": 8},
        ]
        if asset_id:
            elements.append({"id": "logo", "type": "image", "mode": "static", "asset_id": asset_id,
                             "x": 110, "y": 5, "w": 30, "h": 15})
        body = {"name": "Invoice", "layout": {"page": {"size": "A5"}, "elements": elements}, **extra}
        resp = self.client.post("/api/v1/templates/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.json()

    def publish(self, tpl):
        resp = self.client.post(f"/api/v1/templates/{tpl['id']}/publish/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()

    # ── templates / assets ──────────────────────────────────────────────

    def test_create_template_derives_page_fields_and_slug(self):
        tpl = self.create_template()
        self.assertEqual(tpl["slug"], "invoice")
        self.assertEqual(tpl["page_size"], "A5")
        self.assertEqual(tpl["width_mm"], "148.00")
        self.assertEqual(tpl["status"], "draft")
        self.assertEqual(self.create_template()["slug"], "invoice-2")

    def test_invalid_layout_returns_field_errors(self):
        resp = self.client.post("/api/v1/templates/", {
            "name": "Bad", "layout": {"page": {"size": "A4"}, "elements": [
                {"id": "x", "type": "text", "mode": "variable", "key": "Bad Key", "x": 0, "y": 0, "w": 300, "h": 5}
            ]}}, format="json")
        self.assertEqual(resp.status_code, 400)
        errs = resp.json()["layout"]
        self.assertIn("elements[0].key", errs)
        self.assertIn("elements[0].w", errs)

    def test_unknown_asset_rejected(self):
        resp = self.client.post("/api/v1/templates/", {
            "name": "X", "layout": {"page": {"size": "A4"}, "elements": [
                {"id": "i", "type": "image", "mode": "static", "asset_id": "00000000-0000-0000-0000-000000000000",
                 "x": 0, "y": 0, "w": 10, "h": 10}]}}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("assets", resp.json()["layout"])

    def test_asset_stored_in_db_and_served(self):
        asset_id = self.upload_asset()
        asset = TemplateAsset.objects.get(pk=asset_id)
        self.assertIsNotNone(asset.data)
        self.assertFalse(asset.file)  # nothing written to MEDIA_ROOT
        listed = self.client.get(f"/api/v1/assets/{asset_id}/").json()
        self.assertEqual(listed["url"], f"http://testserver/api/v1/assets/{asset_id}/file/")
        resp = self.client.get(listed["url"])
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "image/png")
        self.assertIn("immutable", resp["Cache-Control"])
        self.assertEqual(Image.open(io.BytesIO(resp.content)).size, (60, 30))

    def test_static_image_is_rendered_from_db(self):
        from documents.services import load_asset
        asset_id = self.upload_asset()
        content, mime = load_asset(asset_id)
        self.assertEqual(mime, "image/png")
        self.assertTrue(content.startswith(b"\x89PNG"))
        self.publish(self.create_template(asset_id))
        url = self.client.get("/api/v1/generate/invoice/?customer_name=x&format=png&dpi=72").json()["download_url"]
        img = Image.open(io.BytesIO(self.client.get(url).content)).convert("RGB")
        # the red logo sits at x=110..140mm, y=5..20mm on the A5 page
        px = img.getpixel((round(125 / 25.4 * 72), round(12 / 25.4 * 72)))
        self.assertEqual(px[0] > 200 and px[1] < 60 and px[2] < 60, True, px)

    def test_asset_upload_rejects_non_images(self):
        bogus = io.BytesIO(b"<svg onload=alert(1)>")
        bogus.name = "x.png"
        resp = self.client.post("/api/v1/assets/", {"file": bogus}, format="multipart")
        self.assertEqual(resp.status_code, 400)

    def test_used_asset_cannot_be_deleted(self):
        asset_id = self.upload_asset()
        self.create_template(asset_id)
        self.assertEqual(self.client.delete(f"/api/v1/assets/{asset_id}/").status_code, 409)

    def test_preview_uses_samples_and_unsaved_layout(self):
        tpl = self.create_template()
        resp = self.client.post(f"/api/v1/templates/{tpl['id']}/preview/", {"format": "png", "dpi": 72},
                                format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "image/png")

        unsaved = {"page": {"size": "A6"}, "elements": []}
        resp = self.client.post(f"/api/v1/templates/{tpl['id']}/preview/", {"layout": unsaved}, format="json")
        self.assertEqual(resp["Content-Type"], "application/pdf")

    def test_schema_and_versions(self):
        tpl = self.create_template()
        self.publish(tpl)
        schema = self.client.get(f"/api/v1/templates/{tpl['id']}/schema/").json()
        self.assertEqual([f["key"] for f in schema["fields"]], ["customer_name", "amount"])
        self.assertIn("customer_name=", schema["examples"]["get"])
        self.publish(tpl)
        versions = self.client.get(f"/api/v1/templates/{tpl['id']}/versions/").json()
        self.assertEqual([v["version"] for v in versions], [2, 1])

    # ── generate / download ─────────────────────────────────────────────

    def test_generate_requires_published_template(self):
        self.create_template()
        resp = self.client.get("/api/v1/generate/invoice/?customer_name=x")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(self.client.get("/api/v1/generate/nope/").status_code, 404)

    def test_generate_via_query_params_and_download(self):
        self.publish(self.create_template(self.upload_asset()))
        resp = self.client.get("/api/v1/generate/invoice/", {
            "customer_name": "Rahul", "amount": "1500", "file_name": "../../etc/inv 42.pdf", "foo": "bar",
        })
        self.assertEqual(resp.status_code, 201, resp.content)
        body = resp.json()
        self.assertEqual(body["format"], "pdf")
        self.assertEqual(body["file_name"], "etcinv 42.pdf")
        self.assertEqual(body["expires_in"], 300)
        self.assertIn("foo", body["warnings"][0])

        dl = self.client.get(body["download_url"])
        self.assertEqual(dl.status_code, 200)
        self.assertEqual(dl["Content-Type"], "application/pdf")
        self.assertTrue(dl.content.startswith(b"%PDF"))
        self.assertIn('attachment; filename="etcinv 42.pdf"', dl["Content-Disposition"])
        self.assertIn("inline", self.client.get(body["download_url"] + "?inline=1")["Content-Disposition"])

        doc = GeneratedDocument.objects.get(pk=body["document_id"])
        self.assertEqual(doc.template_version.version, 1)

    def test_generate_via_post_body_image_format(self):
        self.publish(self.create_template())
        resp = self.client.post("/api/v1/generate/invoice/", {
            "format": "jpeg", "dpi": 9999, "data": {"customer_name": "Priya", "amount": 10},
        }, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.json()["format"], "jpg")
        dl = self.client.get(resp.json()["download_url"])
        img = Image.open(io.BytesIO(dl.content))
        self.assertEqual(img.format, "JPEG")
        self.assertAlmostEqual(img.width, 148 / 25.4 * 300, delta=1)  # dpi clamped to 300

    def test_flat_post_body_and_body_overrides_query(self):
        self.publish(self.create_template())
        resp = self.client.post("/api/v1/generate/invoice/?customer_name=FromQuery&format=png",
                                {"customer_name": "FromBody", "format": "pdf"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.json()["format"], "pdf")

    def test_generate_validation_errors(self):
        self.publish(self.create_template())
        resp = self.client.get("/api/v1/generate/invoice/", {"amount": "abc", "format": "docx"})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("format", resp.json()["errors"])
        resp = self.client.get("/api/v1/generate/invoice/", {"amount": "abc"})
        self.assertEqual(set(resp.json()["errors"]), {"customer_name", "amount"})

    def test_draft_changes_do_not_affect_published_output(self):
        tpl = self.create_template()
        self.publish(tpl)
        layout = Template.objects.get(pk=tpl["id"]).layout
        layout["elements"].append({"id": "extra", "type": "text", "mode": "variable", "key": "extra",
                                   "required": True, "x": 10, "y": 50, "w": 50, "h": 8})
        resp = self.client.patch(f"/api/v1/templates/{tpl['id']}/", {"layout": layout}, format="json")
        self.assertTrue(resp.json()["has_unpublished_changes"])
        # still generates with v1, which doesn't require "extra"
        self.assertEqual(self.client.get("/api/v1/generate/invoice/?customer_name=x").status_code, 201)

    def test_expired_or_unknown_link_returns_410(self):
        self.publish(self.create_template())
        url = self.client.get("/api/v1/generate/invoice/?customer_name=x").json()["download_url"]
        caches["documents"].clear()  # simulate TTL expiry
        self.assertEqual(self.client.get(url).status_code, 410)
        self.assertEqual(self.client.get("/api/v1/documents/nope/download/").status_code, 410)

    # ── link_field: download URL built from a field value ──────────────

    def test_link_field_must_be_a_variable_text_field(self):
        tpl = self.create_template()
        resp = self.client.patch(f"/api/v1/templates/{tpl['id']}/", {"link_field": "nope"}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("link_field", resp.json())
        resp = self.client.patch(f"/api/v1/templates/{tpl['id']}/", {"link_field": "customer_name"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["link_field"], "customer_name")

    def test_generate_with_link_field(self):
        tpl = self.create_template(link_field="customer_name")
        self.publish(tpl)
        body = self.client.get("/api/v1/generate/invoice/", {"customer_name": "ABC1234567"}).json()
        self.assertEqual(body["download_url"], "http://testserver/d/ABC1234567")
        self.assertEqual(body["file_name"], "ABC1234567.pdf")

        dl = self.client.get("/d/abc1234567")  # case-insensitive
        self.assertEqual(dl.status_code, 200)
        self.assertTrue(dl.content.startswith(b"%PDF"))
        self.assertIn('filename="ABC1234567.pdf"', dl["Content-Disposition"])

        # old-style EPIC with slashes
        body = self.client.get("/api/v1/generate/invoice/", {"customer_name": "UP/12/345/678"}).json()
        self.assertEqual(body["download_url"], "http://testserver/d/UP/12/345/678")
        self.assertEqual(body["file_name"], "UP-12-345-678.pdf")
        self.assertEqual(self.client.get("/d/UP/12/345/678").status_code, 200)

        self.assertEqual(self.client.get("/d/UNKNOWN1").status_code, 410)

    def test_epic_link_is_normalised(self):
        tpl = self.create_template(link_field="customer_name")
        layout = Template.objects.get(pk=tpl["id"]).layout
        layout["elements"][1]["validate_as"] = "epic"
        self.client.patch(f"/api/v1/templates/{tpl['id']}/", {"layout": layout}, format="json")
        self.publish(tpl)
        body = self.client.get("/api/v1/generate/invoice/", {"customer_name": "pba2405355"}).json()
        self.assertEqual(body["download_url"], "http://testserver/d/PBA2405355")
        self.assertEqual(body["file_name"], "PBA2405355.pdf")
        resp = self.client.get("/api/v1/generate/invoice/", {"customer_name": "PBA 240"})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("PBA2405355", resp.json()["errors"]["customer_name"][0])

    def test_link_field_value_required_and_url_safe(self):
        self.publish(self.create_template(link_field="customer_name"))
        for bad in ("", "ABC 123", "../etc", "a?b"):
            resp = self.client.get("/api/v1/generate/invoice/", {"customer_name": bad} if bad else {})
            self.assertEqual(resp.status_code, 400, bad)
            self.assertIn("customer_name", resp.json()["errors"])

    @override_settings(SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"))
    def test_https_link_behind_proxy(self):
        self.publish(self.create_template(link_field="customer_name"))
        body = self.client.get("/api/v1/generate/invoice/", {"customer_name": "XYZ9"},
                               HTTP_X_FORWARDED_PROTO="https", HTTP_HOST="testserver").json()
        self.assertEqual(body["download_url"], "https://testserver/d/XYZ9")

    def test_render_failure_returns_500(self):
        self.publish(self.create_template())
        with mock.patch("documents.services.render", side_effect=RuntimeError("boom")):
            resp = self.client.get("/api/v1/generate/invoice/?customer_name=x")
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(resp.json(), {"detail": "Rendering failed."})
