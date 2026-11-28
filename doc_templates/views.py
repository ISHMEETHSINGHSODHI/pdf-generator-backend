import logging
from urllib.parse import urlencode

from django.conf import settings
from django.db import transaction
from django.db.models import Max
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from documents import request_input, services
from rendering import page_sizes
from rendering.layout import fields_schema, referenced_asset_ids
from rendering.payload import sample_data, validate_payload
from rendering.pdf import FORMATS, normalise_format

from .models import Template, TemplateAsset, TemplateVersion
from .serializers import (
    TemplateAssetSerializer,
    TemplateListSerializer,
    TemplateSerializer,
    TemplateVersionSerializer,
    validate_layout_or_raise,
)

logger = logging.getLogger(__name__)


class PageSizesView(APIView):
    def get(self, request):
        return Response({"sizes": page_sizes.as_list(), "orientations": list(page_sizes.ORIENTATIONS)})


class FontsView(APIView):
    def get(self, request):
        return Response({"fonts": settings.PDF_FONTS, "default": settings.PDF_DEFAULT_FONT})


class AssetViewSet(mixins.CreateModelMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                   mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """Upload (multipart field `file`), list, get and delete template images."""

    queryset = TemplateAsset.objects.defer("data")
    serializer_class = TemplateAssetSerializer

    @action(detail=True, methods=["get"], url_path="file")
    def file(self, request, pk=None):
        """The image itself. Content never changes for an id, so cache hard."""
        asset = get_object_or_404(TemplateAsset, pk=pk)
        content = asset.read_bytes()
        if content is None:
            return Response({"detail": "Image data is missing."}, status=status.HTTP_404_NOT_FOUND)
        resp = HttpResponse(content, content_type=asset.mime_type)
        resp["Cache-Control"] = "public, max-age=31536000, immutable"
        resp["X-Content-Type-Options"] = "nosniff"
        resp["Content-Disposition"] = f'inline; filename="{asset.pk}"'
        return resp

    def destroy(self, request, *args, **kwargs):
        asset = self.get_object()
        asset_id = str(asset.pk)
        used_in = [t.name for t in Template.objects.only("name", "layout")
                   if asset_id in referenced_asset_ids(t.layout)]
        used_in += [str(v) for v in TemplateVersion.objects.select_related("template")
                    if asset_id in referenced_asset_ids(v.layout)]
        if used_in:
            return Response({"detail": "Asset is used by templates.", "used_in": sorted(set(used_in))},
                            status=status.HTTP_409_CONFLICT)
        if asset.file:
            asset.file.delete(save=False)
        asset.delete()
        services.forget_asset(asset_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class TemplateViewSet(viewsets.ModelViewSet):
    """Template CRUD + preview / publish / schema / duplicate / versions."""

    queryset = Template.objects.select_related("current_version")

    def get_serializer_class(self):
        return TemplateListSerializer if self.action == "list" else TemplateSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        if s := self.request.query_params.get("status"):
            qs = qs.filter(status=s)
        if q := self.request.query_params.get("search"):
            qs = qs.filter(name__icontains=q)
        return qs

    # -- preview: render the *draft* with sample/partial data, return the file inline
    def get_throttles(self):
        if self.action == "preview":
            self.throttle_scope = "preview"
            return [ScopedRateThrottle()]
        return super().get_throttles()

    @action(detail=True, methods=["get", "post"])
    def preview(self, request, pk=None):
        tpl = self.get_object()
        data, options = request_input.collect(request)
        fmt = normalise_format(options.get("format"), tpl.default_format)
        if fmt is None:
            return Response({"errors": {"format": [f"Must be one of: {', '.join(FORMATS)}."]}}, status=400)

        layout = tpl.layout
        if isinstance(request.data, dict) and isinstance(request.data.get("layout"), dict):
            # Let the designer preview unsaved changes.
            layout = validate_layout_or_raise(request.data["layout"])

        clean, errors, warnings = validate_payload(layout, data, fill_samples=True)
        if errors:
            return Response({"errors": errors}, status=400)
        try:
            result = services.render_document(layout, clean, fmt, options.get("dpi"), title=tpl.name)
        except Exception:
            logger.exception("Preview failed for template %s", tpl.pk)
            return Response({"detail": "Rendering failed."}, status=500)

        resp = HttpResponse(result.content, content_type=result.content_type)
        resp["Content-Disposition"] = f'inline; filename="{tpl.slug}-preview.{FORMATS[fmt][1]}"'
        resp["Cache-Control"] = "no-store"
        resp["X-Render-Ms"] = str(result.render_ms)
        if warnings:
            resp["X-Warnings"] = "; ".join(warnings)[:500]
        return resp

    @action(detail=True, methods=["post"])
    def publish(self, request, pk=None):
        tpl = self.get_object()
        layout = validate_layout_or_raise(tpl.layout)
        with transaction.atomic():
            tpl = Template.objects.select_for_update().get(pk=tpl.pk)
            last = tpl.versions.aggregate(m=Max("version"))["m"] or 0
            version = TemplateVersion.objects.create(
                template=tpl, version=last + 1, layout=layout, fields_schema=fields_schema(layout)
            )
            tpl.current_version = version
            tpl.status = Template.Status.PUBLISHED
            tpl.save(update_fields=["current_version", "status", "updated_at"])
        return Response({"version": version.version, "status": tpl.status,
                         "generate_url": request.build_absolute_uri(reverse("generate", args=[tpl.slug]))})

    @action(detail=True, methods=["post"])
    def archive(self, request, pk=None):
        tpl = self.get_object()
        tpl.status = Template.Status.ARCHIVED
        tpl.save(update_fields=["status", "updated_at"])
        return Response({"status": tpl.status})

    @action(detail=True, methods=["post"])
    def duplicate(self, request, pk=None):
        src = self.get_object()
        name = (request.data.get("name") if isinstance(request.data, dict) else None) or f"{src.name} (copy)"
        copy = Template(
            name=name[:150], slug=TemplateSerializer.unique_slug(name), description=src.description,
            layout=src.layout, default_format=src.default_format, link_field=src.link_field,
        )
        copy.sync_page_fields()
        copy.save()
        return Response(TemplateSerializer(copy, context={"request": request}).data, status=201)

    @action(detail=True, methods=["get"])
    def versions(self, request, pk=None):
        tpl = self.get_object()
        return Response(TemplateVersionSerializer(tpl.versions.all(), many=True).data)

    @action(detail=True, methods=["get"])
    def schema(self, request, pk=None):
        """Describe the generate API for this template (published version,
        or the draft with ?draft=1)."""
        tpl = self.get_object()
        use_draft = request.query_params.get("draft") in ("1", "true") or tpl.current_version is None
        layout = tpl.layout if use_draft else tpl.current_version.layout
        sample = sample_data(layout, for_docs=True)
        url = request.build_absolute_uri(reverse("generate", args=[tpl.slug]))
        simple = {k: v for k, v in sample.items() if not isinstance(v, (list, dict))}
        return Response({
            "template": tpl.slug,
            "version": None if use_draft else tpl.current_version.version,
            "source": "draft" if use_draft else "published",
            "generate_url": url,
            "fields": fields_schema(layout),
            "options": {
                "format": {"choices": list(FORMATS), "default": tpl.default_format},
                "dpi": {"min": 72, "max": settings.IMAGE_OUTPUT_MAX_DPI,
                        "default": settings.IMAGE_OUTPUT_DEFAULT_DPI, "applies_to": ["png", "jpg"]},
                "file_name": {"optional": True},
            },
            "examples": {
                "get": f"{url}?{urlencode(simple)}" if simple else url,
                "post": {"format": tpl.default_format, "data": sample},
            },
        })
