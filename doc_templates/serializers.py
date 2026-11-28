import io
import os

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils.text import slugify
from PIL import Image, ImageOps, UnidentifiedImageError
from rest_framework import serializers

from rendering.layout import LayoutError, referenced_asset_ids, validate_layout

from .models import Template, TemplateAsset, TemplateVersion

ASSET_FORMATS = {"PNG": ("image/png", "png"), "JPEG": ("image/jpeg", "jpg"), "WEBP": ("image/webp", "webp")}


# ── assets ──────────────────────────────────────────────────────────────────

class TemplateAssetSerializer(serializers.ModelSerializer):
    file = serializers.ImageField(write_only=True)
    url = serializers.SerializerMethodField()

    class Meta:
        model = TemplateAsset
        fields = ["id", "file", "url", "original_name", "mime_type", "width_px", "height_px",
                  "size_bytes", "created_at"]
        read_only_fields = ["id", "url", "original_name", "mime_type", "width_px", "height_px",
                            "size_bytes", "created_at"]

    def get_url(self, obj):
        request = self.context.get("request")
        url = obj.file.url
        return request.build_absolute_uri(url) if request else url

    def validate_file(self, f):
        if f.size > settings.ASSET_MAX_BYTES:
            raise serializers.ValidationError(f"File must be at most {settings.ASSET_MAX_BYTES // (1024 * 1024)} MB.")
        try:
            f.seek(0)
            img = Image.open(f)
            if img.width * img.height > settings.ASSET_MAX_PIXELS:
                raise serializers.ValidationError("Image dimensions are too large.")
            img.load()
        except UnidentifiedImageError:
            raise serializers.ValidationError("Not a valid image.") from None
        except Image.DecompressionBombError:
            raise serializers.ValidationError("Image dimensions are too large.") from None
        if img.format not in ASSET_FORMATS:
            raise serializers.ValidationError("Only PNG, JPEG and WEBP images are allowed.")
        return img, f.name

    def create(self, validated_data):
        img, original_name = validated_data["file"]
        fmt = img.format
        mime, ext = ASSET_FORMATS[fmt]

        # Re-encode: applies EXIF rotation, strips metadata and anything
        # embedded in the original file.
        img = ImageOps.exif_transpose(img)
        buf = io.BytesIO()
        if fmt == "JPEG":
            img.convert("RGB").save(buf, "JPEG", quality=92, optimize=True)
        elif fmt == "PNG":
            img.save(buf, "PNG", optimize=True)
        else:
            img.save(buf, "WEBP", quality=92)
        data = buf.getvalue()

        asset = TemplateAsset(
            original_name=os.path.basename(original_name)[:255],
            mime_type=mime,
            width_px=img.width,
            height_px=img.height,
            size_bytes=len(data),
        )
        asset.file.save(f"{asset.id}.{ext}", SimpleUploadedFile(f"{asset.id}.{ext}", data, mime), save=False)
        asset.save()
        return asset


# ── templates ───────────────────────────────────────────────────────────────

def validate_layout_or_raise(layout):
    try:
        layout = validate_layout(layout)
    except LayoutError as e:
        raise serializers.ValidationError(e.errors) from None
    missing = referenced_asset_ids(layout) - {
        str(pk) for pk in TemplateAsset.objects.filter(pk__in=referenced_asset_ids(layout)).values_list("pk", flat=True)
    }
    if missing:
        raise serializers.ValidationError({"assets": [f"Unknown asset id(s): {', '.join(sorted(missing))}"]})
    return layout


class TemplateVersionSerializer(serializers.ModelSerializer):
    class Meta:
        model = TemplateVersion
        fields = ["id", "version", "fields_schema", "created_at"]


class TemplateListSerializer(serializers.ModelSerializer):
    current_version = serializers.IntegerField(source="current_version.version", default=None, read_only=True)

    class Meta:
        model = Template
        fields = ["id", "name", "slug", "description", "page_size", "orientation", "width_mm", "height_mm",
                  "default_format", "link_field", "status", "current_version", "created_at", "updated_at"]


class TemplateSerializer(serializers.ModelSerializer):
    slug = serializers.SlugField(max_length=150, required=False)
    current_version = serializers.IntegerField(source="current_version.version", default=None, read_only=True)
    has_unpublished_changes = serializers.BooleanField(read_only=True)

    class Meta:
        model = Template
        fields = ["id", "name", "slug", "description", "page_size", "orientation", "width_mm", "height_mm",
                  "layout", "default_format", "link_field", "status", "current_version", "has_unpublished_changes",
                  "created_at", "updated_at"]
        read_only_fields = ["id", "page_size", "orientation", "width_mm", "height_mm", "status",
                            "current_version", "has_unpublished_changes", "created_at", "updated_at"]

    def validate_layout(self, layout):
        return validate_layout_or_raise(layout)

    def validate(self, attrs):
        link_field = attrs.get("link_field", self.instance.link_field if self.instance else "")
        if link_field:
            layout = attrs.get("layout") or (self.instance.layout if self.instance else {"elements": []})
            keys = {e["key"] for e in layout.get("elements", [])
                    if e.get("mode") == "variable" and e.get("type") in ("text", "qrcode") and e.get("key")}
            if link_field not in keys:
                raise serializers.ValidationError(
                    {"link_field": [f"'{link_field}' must be a variable text field of this template."]})
        return attrs

    def validate_slug(self, slug):
        qs = Template.objects.filter(slug=slug)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A template with this slug already exists.")
        return slug

    @staticmethod
    def unique_slug(name: str) -> str:
        base = slugify(name)[:140] or "template"
        slug, n = base, 2
        while Template.objects.filter(slug=slug).exists():
            slug = f"{base}-{n}"
            n += 1
        return slug

    def create(self, validated_data):
        validated_data.setdefault("slug", self.unique_slug(validated_data["name"]))
        tpl = Template(**validated_data)
        tpl.sync_page_fields()
        tpl.save()
        return tpl

    def update(self, instance, validated_data):
        for k, v in validated_data.items():
            setattr(instance, k, v)
        instance.sync_page_fields()
        instance.save()
        return instance
