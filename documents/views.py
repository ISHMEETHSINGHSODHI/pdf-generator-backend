import logging

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from doc_templates.models import Template
from rendering.payload import validate_payload
from rendering.pdf import FORMATS, normalise_format

from . import request_input, services
from .models import GeneratedDocument

logger = logging.getLogger(__name__)


class GenerateView(APIView):
    """Fill a published template with data and return a temporary download link.

    GET  /api/v1/generate/<slug>/?field=value&...&format=pdf|png|jpg&dpi=150&file_name=x
    POST /api/v1/generate/<slug>/   {"data": {...}, "format": "pdf", "dpi": 150, "file_name": "x"}
    """

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "generate"

    def get(self, request, slug):
        return self._generate(request, slug)

    def post(self, request, slug):
        return self._generate(request, slug)

    def _generate(self, request, slug):
        tpl = get_object_or_404(Template.objects.select_related("current_version"), slug=slug)
        if tpl.status != Template.Status.PUBLISHED or tpl.current_version is None:
            return Response({"detail": "Template is not published."}, status=409)
        version = tpl.current_version

        data, options = request_input.collect(request)
        fmt = normalise_format(options.get("format"), tpl.default_format)
        if fmt is None:
            return Response({"errors": {"format": [f"Must be one of: {', '.join(FORMATS)}."]}}, status=400)

        clean, errors, warnings = validate_payload(version.layout, data)
        if errors:
            return Response({"errors": errors}, status=400)

        ref = None
        if tpl.link_field:
            ref = services.clean_ref(clean.get(tpl.link_field))
            if ref is None:
                return Response({"errors": {tpl.link_field: [
                    "Required for the download link. Use only letters, digits, '-', '_' or '/' (max 100)."
                ]}}, status=400)

        try:
            result = services.render_document(version.layout, clean, fmt, options.get("dpi"), title=tpl.name)
        except Exception:
            logger.exception("Render failed for template %s v%s", tpl.slug, version.version)
            return Response({"detail": "Rendering failed."}, status=500)

        default_name = ref.replace("/", "-") if ref else tpl.slug
        file_name = services.safe_file_name(options.get("file_name"), default_name, fmt)
        if ref:
            expires_at = services.store_by_ref(ref, result.content, result.content_type, file_name)
            download_url = request.build_absolute_uri(reverse("document-by-ref", args=[ref]))
        else:
            token, expires_at = services.store(result.content, result.content_type, file_name)
            download_url = request.build_absolute_uri(reverse("document-download", args=[token]))

        doc = GeneratedDocument.objects.create(
            template=tpl, template_version=version, format=fmt, file_name=file_name,
            size_bytes=len(result.content), render_ms=result.render_ms,
            client_ip=request.META.get("REMOTE_ADDR"), expires_at=expires_at,
        )

        body = {
            "document_id": str(doc.id),
            "download_url": download_url,
            "format": fmt,
            "file_name": file_name,
            "size_bytes": len(result.content),
            "expires_at": expires_at,
            "expires_in": settings.DOCUMENT_TTL_SECONDS,
            "template": tpl.slug,
            "template_version": version.version,
        }
        if warnings:
            body["warnings"] = warnings
        resp = Response(body, status=201)
        resp["Cache-Control"] = "no-store"
        return resp


class DownloadView(APIView):
    """Serve a generated file while it is still in the cache.
    ?inline=1 displays it in the browser instead of downloading."""

    def get(self, request, token):
        return file_response(request, services.fetch(token))


class RefDownloadView(APIView):
    """Download by field value, e.g. /d/ABC1234567 (templates with link_field)."""

    def get(self, request, ref):
        return file_response(request, services.fetch_by_ref(ref))


def file_response(request, item):
    if item is None:
        return Response({"detail": "This link has expired or is invalid. Generate the document again."},
                        status=410)
    resp = HttpResponse(item["content"], content_type=item["content_type"])
    disposition = "inline" if request.query_params.get("inline") in ("1", "true") else "attachment"
    resp["Content-Disposition"] = f'{disposition}; filename="{item["file_name"]}"'
    resp["Content-Length"] = str(len(item["content"]))
    resp["Cache-Control"] = "no-store"
    resp["X-Content-Type-Options"] = "nosniff"
    return resp
