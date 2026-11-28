from django.contrib import admin

from .models import Template, TemplateAsset, TemplateVersion


class TemplateVersionInline(admin.TabularInline):
    model = TemplateVersion
    extra = 0
    fields = ["version", "created_at"]
    readonly_fields = ["version", "created_at"]
    can_delete = False
    show_change_link = True


@admin.register(Template)
class TemplateAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "page_size", "orientation", "status", "default_format", "updated_at"]
    list_filter = ["status", "page_size", "default_format"]
    search_fields = ["name", "slug"]
    readonly_fields = ["id", "page_size", "orientation", "width_mm", "height_mm", "current_version",
                       "created_at", "updated_at"]
    inlines = [TemplateVersionInline]


@admin.register(TemplateVersion)
class TemplateVersionAdmin(admin.ModelAdmin):
    list_display = ["template", "version", "created_at"]
    readonly_fields = ["id", "template", "version", "layout", "fields_schema", "created_at"]


@admin.register(TemplateAsset)
class TemplateAssetAdmin(admin.ModelAdmin):
    list_display = ["id", "original_name", "mime_type", "width_px", "height_px", "size_bytes", "created_at"]
    readonly_fields = ["id", "mime_type", "width_px", "height_px", "size_bytes", "created_at"]
